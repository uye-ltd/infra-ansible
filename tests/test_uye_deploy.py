"""Release policy tests with all registry, GitHub and Docker effects replaced."""
import importlib.machinery
import importlib.util
import json
import fcntl
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

EXECUTOR = Path(__file__).resolve().parents[1] / 'roles/uye_deploy/files/uye-deploy'
loader = importlib.machinery.SourceFileLoader('uye_deploy', str(EXECUTOR))
spec = importlib.util.spec_from_loader(loader.name, loader)
module = importlib.util.module_from_spec(spec)
loader.exec_module(module)
REAL_SIGNATURE = module.signature
REAL_PULL_AND_INSPECT = module.pull_and_inspect
REAL_TRUSTED = module.trusted
REAL_DEPLOY = module.deploy
REAL_ATOMIC_WRITE = module.atomic_write
REAL_ALLOWLIST = module.allowlist

A = 'a' * 40
B = 'b' * 40
DA = 'sha256:' + 'a' * 64
DB = 'sha256:' + 'b' * 64
IDENTITY = 'https://github.com/uye-ltd/infra-edge/.github/workflows/ci.yml@refs/heads/main'


def group(images=None):
    return {'name': 'infra-edge', 'github_repo': 'uye-ltd/infra-edge', 'workflow': 'ci.yml',
            'images': images or [{'key': 'nginx', 'repo': 'ghcr.io/uye-ltd/infra-edge',
                                  'project': 'infra-edge', 'service': 'nginx',
                                  'manifest': '/etc/uye-deploy/compose/edge.yml', 'health': 'healthy'}]}


class ReleasePolicyTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.state = Path(self.tmp.name)
        self.state_patch = patch.object(module, 'STATE', self.state)
        self.state_patch.start()
        self.addCleanup(self.state_patch.stop)
        self.commands = []
        self.patches = [
            patch.object(module, 'head', return_value=B),
            patch.object(module, 'forward', return_value=True),
            patch.object(module, 'signature', return_value=DB),
            patch.object(module, 'pull_and_inspect', return_value=DA),
            patch.object(module, 'healthy', side_effect=module.DeployError('not current')),
            patch.object(module, 'previous_image', return_value=(DA, DA)),
            patch.object(module, 'deploy', side_effect=lambda *args: self.commands.append(args)),
            patch.object(module, 'atomic_write'),
            patch.object(module, 'trusted', return_value=None),
        ]
        self.mocks = [item.start() for item in self.patches]
        for item in self.patches:
            self.addCleanup(item.stop)

    def test_verified_release_updates_fixed_service(self):
        result = module.reconcile(group())
        self.assertEqual(result['result'], 'ok')
        self.assertEqual(len(self.commands), 1)
        self.assertEqual(self.commands[0][0]['service'], 'nginx')
        self.assertEqual(self.commands[0][1], DB)
        self.assertEqual(self.commands[0][3], (DA, DA))

    def test_non_fast_forward_never_mutates(self):
        (self.state / 'infra-edge.json').write_text(json.dumps({'sha': A, 'digests': {'nginx': DA}}))
        self.mocks[1].return_value = False
        with self.assertRaisesRegex(module.DeployError, 'fast-forward'):
            module.reconcile(group())
        self.assertFalse(self.commands)

    def test_retargeted_accepted_sha_never_mutates(self):
        (self.state / 'infra-edge.json').write_text(json.dumps({'sha': B, 'digests': {'nginx': DA}}))
        with self.assertRaisesRegex(module.DeployError, 'retargeted'):
            module.reconcile(group())
        self.assertFalse(self.commands)

    def test_two_groups_of_one_repository_are_released_separately(self):
        """uye-mail-server can be added at a commit that uye-mail has already accepted."""
        relay, server = (dict(group([{'key': key, 'repo': f'ghcr.io/uye-ltd/uye-mail-{key}', 'project': name, 'service': name}]),
                              name=name, github_repo='uye-ltd/uye-mail')
                         for name, key in (('uye-mail', 'relay'), ('uye-mail-server', 'server')))
        accepted = json.dumps({'sha': B, 'digests': {'relay': DB}})
        (self.state / 'uye-mail.json').write_text(accepted)
        with patch.object(module, 'atomic_write', wraps=REAL_ATOMIC_WRITE):
            self.assertEqual(module.reconcile(server)['result'], 'ok')
            self.assertEqual(json.loads((self.state / 'uye-mail-server.json').read_text())['digests'], {'server': DB})
            self.mocks[6].side_effect = module.DeployError('health failed')
            with self.assertRaisesRegex(module.DeployError, 'health failed'):
                module.reconcile(server)
        # Neither the accepted release nor the failed one touched the relay.
        self.assertEqual((self.state / 'uye-mail.json').read_text(), accepted)
        self.assertEqual({call.args[0]['project'] for call in self.mocks[6].call_args_list}, {'uye-mail-server'})
        self.mocks[6].reset_mock(side_effect=True)
        self.assertEqual(module.reconcile(relay)['result'], 'ok')

    def test_same_postgres_sha_can_add_only_the_verified_pooler(self):
        items = [dict(key=key, repo=f"ghcr.io/uye-ltd/{key}")
                 for key in ("postgres", "pg-backup", "pgbouncer")]
        release = dict(group(items), name="infra-postgres", github_repo="uye-ltd/infra-postgres")
        state = self.state / "infra-postgres.json"
        state.write_text(json.dumps({"sha": B, "digests": {"postgres": DB, "pg-backup": DB}}))
        result = module.reconcile(release, check=True)
        self.assertEqual(result["digests"]["pgbouncer"], DB)
        state.write_text(json.dumps({"sha": B, "digests": {"postgres": DA, "pg-backup": DB}}))
        with self.assertRaisesRegex(module.DeployError, "retargeted"):
            module.reconcile(release, check=True)

    def test_postgres_pooler_check_failure_rolls_back_release_after_provisioning(self):
        items = [dict(key=key, repo=f"ghcr.io/uye-ltd/{key}", service=key)
                 for key in ("postgres", "pg-backup", "pgbouncer")]
        release = dict(group(items), name="infra-postgres", github_repo="uye-ltd/infra-postgres")
        events = []
        def check(argv):
            events.append(argv)
            raise module.DeployError("failed")
        with patch.object(module, "postgres_provision", side_effect=lambda: events.append("provision")), \
             patch.object(module, "container", return_value={"Id": "pooler"}), \
             patch.object(module, "run", side_effect=check):
            with self.assertRaisesRegex(module.DeployError, "PgBouncer tenant connection check failed"):
                module.reconcile(release)
        self.assertEqual(events, ["provision", ["docker", "exec", "pooler",
                                                 "/usr/local/bin/check-tenants", "--reload"]])
        self.assertEqual([call[0]["key"] for call in self.commands],
                         ["postgres", "pg-backup", "pgbouncer", "pgbouncer", "pg-backup", "postgres"])

    def test_latest_mismatch_never_mutates(self):
        self.mocks[2].side_effect = [DB, DA]
        with self.assertRaisesRegex(module.DeployError, 'latest does not match'):
            module.reconcile(group())
        self.assertFalse(self.commands)

    def test_exact_signer_identity_and_issuer_are_required(self):
        raw = json.dumps([{'critical': {'image': {'docker-manifest-digest': DB}}}])
        with patch.object(module, 'run', return_value=raw) as command:
            self.assertEqual(REAL_SIGNATURE('ghcr.io/uye-ltd/infra-edge', B, IDENTITY), DB)
        argv = command.call_args.args[0]
        self.assertEqual(argv[argv.index('--certificate-identity') + 1], IDENTITY)
        self.assertEqual(argv[argv.index('--certificate-oidc-issuer') + 1],
                         'https://token.actions.githubusercontent.com')

    def test_pull_failure_never_mutates(self):
        self.mocks[3].side_effect = module.DeployError('pull failed')
        with self.assertRaisesRegex(module.DeployError, 'pull failed'):
            module.reconcile(group())
        self.assertFalse(self.commands)

    def test_failed_update_is_retried_after_restart(self):
        with patch.object(module, 'atomic_write', wraps=REAL_ATOMIC_WRITE):
            self.mocks[6].side_effect = module.DeployError('health failed')
            with self.assertRaisesRegex(module.DeployError, 'health failed'):
                module.reconcile(group())
            self.assertFalse((self.state / 'infra-edge.json').exists())
            self.mocks[6].side_effect = lambda *args: self.commands.append(args)
            self.assertEqual(module.reconcile(group())['result'], 'ok')
            self.assertEqual(json.loads((self.state / 'infra-edge.json').read_text())['sha'], B)
            self.assertEqual(len(self.commands), 1)

    def test_commit_hash_is_a_full_sha1_or_sha256(self):
        for value in ('a' * 40, 'a' * 64):
            self.assertEqual(module.valid_sha(value), value)
        for value in ('a' * 39, 'a' * 41, 'a' * 63, 'a' * 65, 'A' * 40, 'g' * 64, 'a' * 40 + '\n', None):
            with self.subTest(value=value), self.assertRaisesRegex(module.DeployError, 'invalid commit SHA'):
                module.valid_sha(value)

    def test_cosign_exit_code_sets_the_reason_and_never_mutates(self):
        self.mocks[2].side_effect = REAL_SIGNATURE
        for code, reason in ((11, 'no image for main SHA yet: CI is running or failed'),
                             (12, 'cosign failed (12)')):
            failed = module.subprocess.CompletedProcess([], code, stdout='', stderr='')
            with self.subTest(code=code), patch.object(module.subprocess, 'run', return_value=failed):
                with self.assertRaises(module.DeployError) as caught:
                    module.reconcile(group())
                self.assertEqual(str(caught.exception), reason)
                self.assertFalse(self.commands)

    def test_missing_sha_signature_never_mutates(self):
        self.mocks[2].side_effect = module.DeployError('signature rejected')
        with self.assertRaisesRegex(module.DeployError, 'signature rejected'):
            module.reconcile(group())
        self.assertFalse(self.commands)

    def test_missing_provenance_never_mutates(self):
        self.mocks[3].side_effect = module.DeployError('image revision mismatch')
        with self.assertRaisesRegex(module.DeployError, 'revision mismatch'):
            module.reconcile(group())
        self.assertFalse(self.commands)

    def test_changed_main_never_mutates(self):
        self.mocks[0].side_effect = [B, A]
        with self.assertRaisesRegex(module.DeployError, 'main changed'):
            module.reconcile(group())
        self.assertFalse(self.commands)

    def test_postgres_provision_failure_restores_previous_signed_image(self):
        postgres = dict(group(), name='infra-postgres')
        calls = []
        self.mocks[6].side_effect = lambda item, digest, image_id, rollback=None: calls.append(digest)
        with patch.object(module, 'postgres_provision', side_effect=module.DeployError('psql failed')), \
             patch.object(module, 'atomic_write') as write:
            with self.assertRaisesRegex(module.DeployError, 'psql failed'):
                module.reconcile(postgres)
        self.assertEqual(calls, [DB, DA])
        write.assert_not_called()

    def test_user_sync_failure_reports_error_without_rollback(self):
        for name, helper in (('infra-mongodb', 'uye-mongodb-sync'), ('infra-rabbitmq', 'uye-rabbitmq-sync'),
                             ('infra-keycloak', 'uye-keycloak-sync')):
            calls = []
            self.mocks[6].side_effect = lambda item, digest, image_id, rollback=None: calls.append(digest)
            with self.subTest(group=name), \
                 patch.object(module, 'sync_users', side_effect=module.DeployError('no password for: app')) as hook, \
                 patch.object(module, 'atomic_write') as write:
                result = module.reconcile(dict(group(), name=name))
                hook.assert_called_once_with(helper)
                self.assertEqual(result['result'], 'error')
                self.assertEqual(result['reason'], 'user sync failed: no password for: app')
                self.assertEqual(result['digests'], {'nginx': DB})
                self.assertEqual(calls, [DB])
                self.assertTrue(write.call_args.args[0].name == f'{name}.json')

    def test_user_sync_runs_after_state_is_written(self):
        order = []
        with patch.object(module, 'atomic_write', side_effect=lambda *args, **kwargs: order.append('state')), \
             patch.object(module, 'sync_users', side_effect=lambda helper: order.append(helper)):
            self.assertEqual(module.reconcile(dict(group(), name='infra-rabbitmq'))['result'], 'ok')
        self.assertEqual(order, ['state', 'uye-rabbitmq-sync'])

    def test_other_groups_run_no_sync_hook(self):
        with patch.object(module, 'sync_users') as hook, patch.object(module, 'postgres_provision') as provision:
            self.assertEqual(module.reconcile(group())['result'], 'ok')
        hook.assert_not_called()
        provision.assert_not_called()

    def test_image_without_a_service_is_verified_and_recorded_but_never_deployed(self):
        images = group()['images'] + [{'key': 'job', 'repo': 'ghcr.io/uye-ltd/job'}]
        with patch.object(module, 'atomic_write') as write:
            self.assertEqual(module.reconcile(group(images))['result'], 'ok')
        self.assertEqual([call[0]['key'] for call in self.commands], ['nginx'])
        self.assertEqual([call.args[0] for call in self.mocks[3].call_args_list],
                         ['ghcr.io/uye-ltd/infra-edge', 'ghcr.io/uye-ltd/job'])
        self.assertEqual(json.loads(write.call_args.args[1])['digests'], {'nginx': DB, 'job': DB})
        with patch.object(module, 'read_json', return_value={'groups': [group(images)]}):
            self.assertEqual(len(REAL_ALLOWLIST()), 1)

    def test_check_mode_runs_no_hooks(self):
        with patch.object(module, 'sync_users') as hook:
            self.assertEqual(module.reconcile(dict(group(), name='infra-mongodb'), check=True)['result'], 'verified')
        hook.assert_not_called()

    def test_sync_helper_failure_detail_is_sanitized(self):
        completed = module.subprocess.CompletedProcess([], 1, '', 'noise\nmongodb sync failed: \x1b[31mno password\n')
        with patch.object(module.subprocess, 'run', return_value=completed) as command:
            with self.assertRaisesRegex(module.DeployError, r'^mongodb sync failed: \?\[31mno password$'):
                module.sync_users('uye-mongodb-sync')
        self.assertEqual(command.call_args.args[0], ['/usr/local/libexec/uye-mongodb-sync'])
        self.assertEqual(command.call_args.kwargs['env'], module.ENV)

    def test_hook_error_makes_main_exit_nonzero(self):
        lock_dir = self.state
        result = {'sha': B, 'digests': {}, 'result': 'error', 'reason': 'user sync failed: x'}
        with patch.object(module, 'STATUS', lock_dir / 'status.json'), \
             patch.object(module, 'allowlist', return_value=[dict(group(), name='infra-mongodb')]), \
             patch.object(module, 'reconcile', return_value=result), \
             patch.object(module.os, 'geteuid', return_value=0), \
             patch.object(module.os, 'environ', {}), \
             patch.object(module.sys, 'argv', ['uye-deploy']):
            self.assertEqual(module.main(), 1)

    def test_later_service_failure_restores_earlier_signed_image(self):
        images = group()['images'] + [{'key': 'second', 'repo': 'ghcr.io/uye-ltd/second',
                                      'project': 'infra-edge', 'service': 'second',
                                      'manifest': '/etc/uye-deploy/compose/second.yml'}]
        calls = []
        def deployment(item, digest, image_id, rollback=None):
            calls.append((item['service'], digest))
            if item['service'] == 'second' and digest == DB:
                raise module.DeployError('second health failed')
        self.mocks[6].side_effect = deployment
        with self.assertRaisesRegex(module.DeployError, 'second health failed'):
            module.reconcile(group(images))
        self.assertEqual(calls, [('nginx', DB), ('second', DB), ('nginx', DA)])

    def shared_image_release(self):
        """Two services of one repository, as the server and the worker of uyecat."""
        return dict(group([{'key': key, 'repo': 'ghcr.io/uye-ltd/uyecat-server', 'project': 'uyecat',
                            'service': f'uyecat-{key}'} for key in ('server', 'worker')]),
                    name='uyecat', github_repo='uye-ltd/uyecat', workflow='deploy.yml')

    def test_services_of_one_image_are_updated_in_order_and_recorded_apart(self):
        with patch.object(module, 'atomic_write', wraps=REAL_ATOMIC_WRITE):
            self.assertEqual(module.reconcile(self.shared_image_release())['result'], 'ok')
        self.assertEqual([call[0]['service'] for call in self.commands], ['uyecat-server', 'uyecat-worker'])
        self.assertEqual(json.loads((self.state / 'uyecat.json').read_text())['digests'], {'server': DB, 'worker': DB})

    def test_failing_worker_rolls_back_the_server_of_the_same_image(self):
        def deploy(item, *args):
            self.commands.append((item, *args))
            if item['service'] == 'uyecat-worker' and len(args) == 3:
                raise module.DeployError('update failed; previous signed digest restored')
        self.mocks[6].side_effect = deploy
        with self.assertRaisesRegex(module.DeployError, 'previous signed digest restored'):
            module.reconcile(self.shared_image_release())
        self.assertEqual([(call[0]['service'], call[1]) for call in self.commands],
                         [('uyecat-server', DB), ('uyecat-worker', DB), ('uyecat-server', DA)])
        self.assertFalse((self.state / 'uyecat.json').exists())

    def test_services_of_one_image_render_apart_and_keep_their_rollback_digest(self):
        release = self.shared_image_release()
        (self.state / 'rendered').mkdir()
        repo = release['images'][0]['repo']
        inspect = json.dumps([{'RepoDigests': [f'{repo}@{DA}']}])
        manifest = self.state / 'manifest.yml'
        manifest.write_text('image: __UYE_VERIFIED_IMAGE__\n')
        with patch.object(module, 'atomic_write', wraps=REAL_ATOMIC_WRITE), \
             patch.object(module, 'run', return_value=''), \
             patch.object(module, 'healthy', return_value=None):
            for item in release['images']:
                REAL_DEPLOY(dict(item, manifest=str(manifest)), DB, DA)
        self.assertEqual(sorted(path.name for path in (self.state / 'rendered').iterdir()),
                         ['uyecat-uyecat-server.yml', 'uyecat-uyecat-worker.yml'])
        with patch.object(module, 'container', return_value={'Image': DA}), \
             patch.object(module, 'run', return_value=inspect), \
             patch.object(module, 'signature', return_value=DA):
            self.patches[5].stop()
            for item in release['images']:
                self.assertEqual(module.previous_image(item, 'identity'), (DA, DA))
            self.patches[5].start()

    def test_partial_multi_image_release_never_mutates(self):
        images = group()['images'] + [{'key': 'second', 'repo': 'ghcr.io/uye-ltd/second',
                                      'project': 'infra-edge', 'service': 'second',
                                      'manifest': '/etc/uye-deploy/compose/second.yml'}]
        self.mocks[2].side_effect = [DB, DB, DB, module.DeployError('second absent')]
        with self.assertRaisesRegex(module.DeployError, 'second absent'):
            module.reconcile(group(images))
        self.assertFalse(self.commands)

    def test_multiple_signature_digests_rejected(self):
        raw = json.dumps([{'critical': {'image': {'docker-manifest-digest': digest}}} for digest in (DA, DB)])
        with patch.object(module, 'run', return_value=raw):
            with self.assertRaisesRegex(module.DeployError, 'multiple'):
                REAL_SIGNATURE('ghcr.io/uye-ltd/infra-edge', B, IDENTITY)

    def test_untrusted_environment_is_rejected_before_process(self):
        with patch.object(module.subprocess, 'run') as command:
            with self.assertRaisesRegex(module.DeployError, 'unexpected executor environment'):
                module.run(['docker', 'ps'], extra_env={'DOCKER_HOST': 'tcp://attacker:2375'})
        command.assert_not_called()

    def test_symlink_state_is_untrusted(self):
        link = self.state / 'linked.json'
        link.symlink_to(self.state / 'missing.json')
        with patch.object(module, 'trusted', wraps=REAL_TRUSTED):
            with self.assertRaises(module.DeployError):
                module.read_json(link)

    def test_health_failure_restores_previous_signed_digest(self):
        template = self.state / 'manifest.yml'
        template.write_text('services:\n  nginx:\n    image: __UYE_VERIFIED_IMAGE__\n')
        item = dict(group()['images'][0], manifest=str(template))
        calls = []
        def command(argv, **kwargs):
            calls.append(argv)
            return ''
        with patch.object(module, 'trusted', return_value=None), \
             patch.object(module, 'run', side_effect=command), \
             patch.object(module, 'healthy', side_effect=[module.DeployError('health failed'), None]), \
             patch.object(module, 'atomic_write') as write:
            with self.assertRaisesRegex(module.DeployError, 'previous signed digest restored'):
                REAL_DEPLOY(item, DB, DB, (DA, DA))
        self.assertEqual(len(calls), 2)
        self.assertTrue(all('--no-build' in call and '--pull' in call and 'never' in call for call in calls))
        self.assertIn('ghcr.io/uye-ltd/infra-edge@' + DA, write.call_args.args[1])

    def test_forged_status_cannot_authorize_release(self):
        (self.state / 'status.json').write_text(json.dumps({'targets': {'infra-edge': {'result': 'ok'}}}))
        self.mocks[2].side_effect = module.DeployError('unsigned candidate')
        with patch.object(module, 'STATUS', self.state / 'status.json'):
            with self.assertRaisesRegex(module.DeployError, 'unsigned candidate'):
                module.reconcile(group())
        self.assertFalse(self.commands)

    def test_allowlist_rejects_arbitrary_service_image_and_path(self):
        for field, value in (('service', '../escape'), ('repo', 'attacker.invalid/image'),
                             ('manifest', '/tmp/attacker.yml')):
            candidate = group()
            candidate['images'][0][field] = value
            with self.subTest(field=field), patch.object(module, 'read_json', return_value={'groups': [candidate]}):
                with self.assertRaises(module.DeployError):
                    REAL_ALLOWLIST()
        self.assertFalse(self.commands)

    def test_second_executor_lock_cannot_mutate(self):
        lock_path = self.state / 'lock'
        with lock_path.open('w') as owner:
            fcntl.flock(owner, fcntl.LOCK_EX | fcntl.LOCK_NB)
            with patch.object(module, 'STATUS', self.state / 'status.json'), \
                 patch.object(module, 'allowlist', return_value=[group()]), \
                 patch.object(module.os, 'geteuid', return_value=0), \
                 patch.object(module.os, 'environ', {}), \
                 patch.object(module.sys, 'argv', ['uye-deploy']):
                with self.assertRaisesRegex(module.DeployError, 'already running'):
                    module.main()
        self.assertFalse(self.commands)

    def test_vault_is_gone_from_executor(self):
        self.assertFalse(hasattr(module, 'vault_sync'))
        self.assertNotIn('vault', EXECUTOR.read_text().lower())

    def test_pull_revision_mismatch_never_updates(self):
        payload = json.dumps([{'Id': DA, 'RepoDigests': ['ghcr.io/uye-ltd/infra-edge@' + DB],
                               'Config': {'Labels': {'org.opencontainers.image.revision': A}}}])
        with patch.object(module, 'run', side_effect=['', payload]):
            with self.assertRaisesRegex(module.DeployError, 'revision or digest mismatch'):
                REAL_PULL_AND_INSPECT('ghcr.io/uye-ltd/infra-edge', DB, B)


class SecretsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.secrets = Path(self.tmp.name)
        for item in (patch.object(module, 'SECRETS_DIR', self.secrets), patch.object(module, 'trusted')):
            item.start()
            self.addCleanup(item.stop)

    def secret(self, name, value):
        path = self.secrets / name
        path.write_text(value + '\n')
        return str(path)

    def test_declared_secrets_are_read_and_validated(self):
        item = {'secrets': {'GRAFANA_ADMIN_PASSWORD': self.secret('grafana-admin-password', 'a' * 64)}}
        self.assertEqual(module.image_secrets(item), {'GRAFANA_ADMIN_PASSWORD': 'a' * 64})
        self.assertEqual(module.image_secrets({}), {})

    def test_invalid_secret_values_are_rejected(self):
        for value in ('', 'A' * 64, 'a' * 63, 'a' * 64 + ' b', 'not hex at all'):
            with self.subTest(value=value):
                item = {'secrets': {'POSTGRES_PASSWORD': self.secret('postgres-superuser', value)}}
                with self.assertRaisesRegex(module.DeployError, 'invalid secret file'):
                    module.image_secrets(item)

    def test_unsafe_secret_names_are_rejected(self):
        path = self.secret('x', 'a' * 64)
        for name in ('DOCKER_HOST', 'COMPOSE_FILE', 'PATH', 'HOME', 'lower', '1ABC', 'A-B', ''):
            with self.subTest(name=name):
                with self.assertRaisesRegex(module.DeployError, 'invalid secret name'):
                    module.image_secrets({'secrets': {name: path}})

    def test_secret_paths_outside_directory_are_rejected(self):
        for path in ('/etc/shadow', str(self.secrets / 'sub' / 'x'), str(self.secrets) + '/../x',
                     str(self.secrets / '.hidden'), 42):
            with self.subTest(path=path):
                with self.assertRaisesRegex(module.DeployError, 'secret'):
                    module.image_secrets({'secrets': {'POSTGRES_PASSWORD': path}})

    def test_untrusted_secret_file_is_rejected(self):
        path = self.secret('postgres-superuser', 'a' * 64)
        with patch.object(module, 'trusted', side_effect=module.DeployError('unsafe trusted path')):
            with self.assertRaisesRegex(module.DeployError, 'unsafe'):
                module.image_secrets({'secrets': {'POSTGRES_PASSWORD': path}})

    def test_run_allows_only_declared_names(self):
        with patch.object(module.subprocess, 'run') as command:
            command.return_value.returncode = 0
            command.return_value.stdout = ''
            module.run(['docker', 'ps'], extra_env={'GRAFANA_SECRET_KEY': 'a' * 64},
                       allowed_env={'GRAFANA_SECRET_KEY': 'a' * 64})
            self.assertEqual(command.call_args.kwargs['env']['GRAFANA_SECRET_KEY'], 'a' * 64)
            command.reset_mock()
            with self.assertRaisesRegex(module.DeployError, 'unexpected executor environment'):
                module.run(['docker', 'ps'], extra_env={'POSTGRES_PASSWORD': 'a' * 64},
                           allowed_env={'GRAFANA_SECRET_KEY': 'a' * 64})
            with self.assertRaisesRegex(module.DeployError, 'invalid secret name'):
                module.run(['docker', 'ps'], extra_env={'DOCKER_HOST': 'x'}, allowed_env={'DOCKER_HOST': 'x'})
        command.assert_not_called()

    def test_deploy_passes_secrets_only_through_process_environment(self):
        template = self.secrets / 'grafana.yml'
        template.write_text('services:\n  grafana:\n    image: __UYE_VERIFIED_IMAGE__\n')
        item = {'key': 'grafana', 'repo': 'ghcr.io/uye-ltd/grafana', 'project': 'infra-observability',
                'service': 'grafana', 'manifest': str(template), 'health': 'healthy',
                'secrets': {'GRAFANA_ADMIN_PASSWORD': self.secret('grafana-admin-password', 'b' * 64),
                            'GRAFANA_SECRET_KEY': self.secret('grafana-secret-key', 'c' * 64)}}
        with patch.object(module, 'STATE', self.secrets), patch.object(module, 'atomic_write'), \
             patch.object(module, 'healthy'), patch.object(module.subprocess, 'run') as command:
            command.return_value.returncode = 0
            command.return_value.stdout = ''
            REAL_DEPLOY(item, DB, DB)
        argv, env = command.call_args.args[0], command.call_args.kwargs['env']
        self.assertNotIn('b' * 64, ' '.join(argv))
        self.assertEqual({key: env[key] for key in env if key.startswith('GRAFANA')},
                         {'GRAFANA_ADMIN_PASSWORD': 'b' * 64, 'GRAFANA_SECRET_KEY': 'c' * 64})
        self.assertEqual(set(env) - set(module.ENV), {'GRAFANA_ADMIN_PASSWORD', 'GRAFANA_SECRET_KEY'})

    def test_allowlist_rejects_bad_secret_declarations(self):
        for secrets in ({'DOCKER_HOST': '/etc/uye-deploy/secrets/x'}, {'OK': '/tmp/x'}, ['POSTGRES_PASSWORD'],
                        {'OK': '/etc/uye-deploy/secrets/../shadow'}):
            candidate = group()
            candidate['images'][0]['secrets'] = secrets
            with self.subTest(secrets=secrets), \
                 patch.object(module, 'SECRETS_DIR', Path('/etc/uye-deploy/secrets')), \
                 patch.object(module, 'read_json', return_value={'groups': [candidate]}):
                with self.assertRaises(module.DeployError):
                    REAL_ALLOWLIST()


class StatusTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.status = Path(self.dir.name) / 'status.json'
        patches = [patch.object(module, 'STATUS', self.status),
                   patch.object(module, 'trusted', lambda *a, **k: None)]
        for item in patches:
            item.start()
            self.addCleanup(item.stop)

    def read(self):
        return json.loads(self.status.read_text())['targets']

    def test_full_run_replaces_all_targets(self):
        self.status.write_text(json.dumps({'targets': {'old-group': {'result': 'ok'}}}))
        module.write_status({'infra-edge': {'result': 'ok'}}, partial=False, known={'infra-edge'})
        self.assertEqual(set(self.read()), {'infra-edge'})

    def test_targeted_run_keeps_other_known_groups(self):
        self.status.write_text(json.dumps({'targets': {
            'infra-edge': {'result': 'ok'}, 'infra-postgres': {'result': 'ok'},
            'infra-vault': {'result': 'ok'}}}))
        module.write_status({'infra-postgres': {'result': 'error', 'reason': 'x'}}, partial=True,
                            known={'infra-edge', 'infra-postgres'})
        targets = self.read()
        self.assertEqual(set(targets), {'infra-edge', 'infra-postgres'})
        self.assertEqual(targets['infra-postgres']['result'], 'error')
        self.assertIn('checked_at', targets['infra-postgres'])
        self.assertNotIn('checked_at', targets['infra-edge'])

    def test_targeted_run_survives_missing_or_damaged_status(self):
        for content in (None, 'not json', '[]'):
            with self.subTest(content=content):
                if content is None:
                    self.status.unlink(missing_ok=True)
                else:
                    self.status.write_text(content)
                module.write_status({'infra-edge': {'result': 'ok'}}, partial=True, known={'infra-edge'})
                self.assertEqual(set(self.read()), {'infra-edge'})


if __name__ == '__main__':
    unittest.main()
