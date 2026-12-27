"""Keycloak hook: runs only when needed, retries after failure, keeps secrets out of argv and output."""
import importlib.machinery
import importlib.util
import io
import json
import re
import subprocess
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

import jinja2
import yaml

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / 'roles/uye_deploy/files/uye-keycloak-sync'
loader = importlib.machinery.SourceFileLoader('uye_keycloak_sync', str(SCRIPT))
spec = importlib.util.spec_from_loader(loader.name, loader)
module = importlib.util.module_from_spec(spec)
loader.exec_module(module)
REAL_TRUSTED = module.trusted_file

DA, DB = 'sha256:' + 'a' * 64, 'sha256:' + 'b' * 64
SECRETS = {'KC_BOOTSTRAP_ADMIN_CLIENT_SECRET': '1' * 64, 'UYE_CONFIG_CLIENT_SECRET': '2' * 64,
           'GRAFANA_CLIENT_SECRET': '3' * 64, 'LEXIKON_CLIENT_SECRET': '5' * 64}
OPTIONAL = {'TURNSTILE_SITE_KEY': '0xSITE-key_1', 'TURNSTILE_SECRET_KEY': '0xSECRET-key_1',
            'GOOGLE_CLIENT_ID': '1-a.apps.googleusercontent.com', 'GOOGLE_CLIENT_SECRET': 'test-client_secret'}
UYEPRESS = {'UYEPRESS_CLIENT_SECRET': '7' * 64}
PERSON = ('first-admin', 'first-admin@example.com', 'temp "pass" $word')
GUEST = 'new.person@example.com'


class HookTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.state, self.marker, self.env = (self.root / n for n in ('state.json', 'applied', 'job.env'))
        self.accept(DA)
        self.write_env()
        self.calls = []
        self.job = subprocess.CompletedProcess([], 0, 'keycloak-config: bootstrap complete\n')
        for item in (patch.object(module, 'STATE', self.state), patch.object(module, 'MARKER', self.marker),
                     patch.object(module, 'JOB_ENV', self.env), patch.object(module, 'trusted_file'),
                     patch.object(module.subprocess, 'run', side_effect=self.docker)):
            item.start()
            self.addCleanup(item.stop)

    def accept(self, digest):
        self.state.write_text(json.dumps({'sha': 'c' * 40, 'digests': {'keycloak': DB, 'keycloak-config': digest}}))

    def write_env(self, **changes):
        values = {'KC_BOOTSTRAP_ADMIN_CLIENT_ID': 'uye-bootstrap', **SECRETS, **changes}
        self.env.write_text(''.join(f'{key}={value}\n' for key, value in values.items()))
        self.env.chmod(0o600)

    def docker(self, argv, **kwargs):
        self.calls.append((argv, kwargs))
        if argv[1] == 'rm':
            return subprocess.CompletedProcess(argv, 1)
        if isinstance(self.job, Exception):
            raise self.job
        return self.job

    def jobs(self):
        return [argv for argv, _ in self.calls if argv[1] == 'run']

    def hook(self, *argv, stdin=''):
        with redirect_stdout(io.StringIO()) as output, patch.object(module.sys, 'stdin', io.StringIO(stdin)):
            module.main(list(argv))
        return output.getvalue()

    def test_first_run_bootstraps_the_accepted_digest_then_stays_unchanged(self):
        self.assertEqual(self.hook(), 'bootstrap applied\n')
        self.assertEqual(self.jobs()[0][-2:], ['ghcr.io/uye-ltd/keycloak-config@' + DA, 'bootstrap'])
        self.calls.clear()
        self.assertEqual(self.hook(), 'unchanged\n')
        self.assertEqual(self.calls, [])

    def test_new_digest_or_secret_runs_again(self):
        self.hook()
        self.accept(DB)
        self.hook()
        self.write_env(GRAFANA_CLIENT_SECRET='4' * 64)
        self.hook()
        self.hook()
        self.assertEqual([job[-2].split('@')[1] for job in self.jobs()], [DA, DB, DB])

    def test_a_secret_unknown_to_the_accepted_image_does_not_stop_it(self):
        """A secret arrives before the image that uses it: the old job gets it, ignores it and succeeds."""
        self.hook()
        self.write_env(LEXIKON_CLIENT_SECRET='6' * 64)
        self.assertEqual(self.hook(), 'bootstrap applied\n')
        self.assertEqual(self.jobs()[-1][-2].split('@')[1], DA)
        self.accept(DB)  # the image that needs it
        self.assertEqual(self.hook(), 'bootstrap applied\n')
        self.assertEqual(self.calls[-2][1]['env']['LEXIKON_CLIENT_SECRET'], '6' * 64)

    def test_a_missing_secret_file_entry_keeps_the_last_success_and_heals(self):
        """The new helper is installed some seconds before the secret is added."""
        self.hook()
        complete, before = self.env.read_text(), self.marker.read_text()
        self.calls.clear()
        self.env.write_text(complete.replace('LEXIKON_CLIENT_SECRET=' + '5' * 64 + '\n', ''))
        with self.assertRaisesRegex(module.SyncError, 'unexpected or missing keys'):
            self.hook()
        self.assertEqual((self.calls, self.marker.read_text()), ([], before))
        self.env.write_text(complete)
        self.assertEqual(self.hook(), 'unchanged\n')

    def test_optional_keys_reach_the_job_in_pairs(self):
        self.hook()
        env = self.calls[-2][1]['env']
        self.assertFalse(set(OPTIONAL) & set(env))
        for names in (('TURNSTILE_SITE_KEY', 'TURNSTILE_SECRET_KEY'), ('GOOGLE_CLIENT_ID', 'GOOGLE_CLIENT_SECRET'), tuple(OPTIONAL)):
            with self.subTest(names):
                self.write_env(**{name: OPTIONAL[name] for name in names})
                self.assertEqual(self.hook(), 'bootstrap applied\n')
                argv, kwargs = self.calls[-2]
                self.assertEqual({k: v for k, v in kwargs['env'].items() if k in OPTIONAL}, {k: OPTIONAL[k] for k in names})
                self.assertFalse(set(OPTIONAL.values()) & set(argv))
                self.assertEqual(self.hook(), 'unchanged\n')

    def test_the_optional_secret_of_uyepress_reaches_the_job_when_it_exists(self):
        self.hook()
        self.assertNotIn('UYEPRESS_CLIENT_SECRET', self.calls[-2][1]['env'])
        self.assertNotIn('UYERADIO_CLIENT_SECRET', self.calls[-2][1]['env'])
        self.write_env(UYERADIO_CLIENT_SECRET='8' * 64)
        self.assertEqual(self.hook(), 'bootstrap applied\n')
        self.assertEqual(self.calls[-2][1]['env']['UYERADIO_CLIENT_SECRET'], '8' * 64)
        for others in ({}, OPTIONAL, {'UYERADIO_CLIENT_SECRET': '8' * 64}):
            with self.subTest(others):
                self.write_env(**UYEPRESS, **others)
                self.assertEqual(self.hook(), 'bootstrap applied\n')
                argv, kwargs = self.calls[-2]
                self.assertEqual(kwargs['env']['UYEPRESS_CLIENT_SECRET'], '7' * 64)
                self.assertNotIn('7' * 64, ' '.join(argv))
                self.assertEqual(self.hook(), 'unchanged\n')
        self.job = subprocess.CompletedProcess([], 1, 'keycloak-config: safe\nkeycloak-config: leak ' + '7' * 64 + '\n')
        self.accept(DB)
        with self.assertRaisesRegex(module.SyncError, 'last message: safe$'):
            self.hook()

    def test_a_malformed_secret_of_uyepress_never_runs_a_container(self):
        for value in ('', '7' * 63, 'A' * 64, '0xSECRET-key_1'):
            with self.subTest(value), self.assertRaisesRegex(module.SyncError, '^invalid value in job.env$'):
                self.write_env(UYEPRESS_CLIENT_SECRET=value)
                self.hook()
        self.assertEqual(self.calls, [])

    def test_optional_keys_that_disappear_reach_the_job_as_absent(self):
        """The job itself decides whether it may run without them."""
        self.write_env(**OPTIONAL)
        self.hook()
        self.write_env()
        self.job = subprocess.CompletedProcess([], 1, 'keycloak-config: registration is on, so x are required\n')
        for _ in range(2):
            with self.assertRaisesRegex(module.SyncError, 'last message: registration is on, so x are required$'):
                self.hook()
        self.assertFalse(set(OPTIONAL) & set(self.calls[-2][1]['env']))

    def test_half_a_pair_or_a_malformed_optional_key_never_runs_a_container(self):
        for name in OPTIONAL:
            with self.subTest(name), self.assertRaisesRegex(module.SyncError, 'unexpected or missing keys'):
                self.write_env(**{name: OPTIONAL[name]})
                self.hook()
            for value in ('', 'with space', '"quoted"', '$(env:PATH)', 'x' * 201):
                with self.subTest((name, value)), self.assertRaisesRegex(module.SyncError, '^invalid value in job.env$'):
                    self.write_env(**{**OPTIONAL, name: value})
                    self.hook()
        self.assertEqual(self.calls, [])

    def test_failure_text_never_repeats_optional_secrets(self):
        self.write_env(**OPTIONAL)
        self.job = subprocess.CompletedProcess([], 1, 'keycloak-config: safe\n' + ''.join(
            f'keycloak-config: leak {OPTIONAL[name]}\n' for name in ('TURNSTILE_SECRET_KEY', 'GOOGLE_CLIENT_SECRET')))
        with self.assertRaisesRegex(module.SyncError, 'last message: safe$'):
            self.hook()

    def test_failure_is_retried_until_success(self):
        self.job = subprocess.CompletedProcess([], 1, 'keycloak-config: applying realms\nstack trace\n')
        for _ in range(2):
            with self.assertRaisesRegex(module.SyncError, r'^bootstrap exited 1, last message: applying realms$'):
                self.hook()
            self.assertFalse(self.marker.exists())
        self.job = subprocess.CompletedProcess([], 0, '')
        self.hook()
        self.assertEqual(self.hook(), 'unchanged\n')
        self.assertEqual(len(self.jobs()), 3)

    def test_failed_change_followed_by_a_revert_runs_again(self):
        self.hook()
        self.accept(DB)
        self.job = subprocess.CompletedProcess([], 1, '')
        with self.assertRaises(module.SyncError):
            self.hook()
        self.accept(DA)
        self.job = subprocess.CompletedProcess([], 0, '')
        self.assertEqual(self.hook(), 'bootstrap applied\n')

    def test_timeout_removes_the_container_and_is_retried(self):
        self.job = subprocess.TimeoutExpired('docker', 1)
        with self.assertRaisesRegex(module.SyncError, '^bootstrap timed out$'):
            self.hook()
        self.assertEqual([argv[1] for argv, _ in self.calls], ['rm', 'run', 'rm'])
        self.assertEqual(self.calls[-1][0], ['docker', 'rm', '-f', 'uye-keycloak-config'])
        self.assertFalse(self.marker.exists())

    def test_time_limits_fit_the_contract_and_the_hook_runner(self):
        runner = int(re.search(r'def sync_users.*?timeout=(\d+)',
                               (SCRIPT.parent / 'uye-deploy').read_text(), re.S)[1])
        self.assertGreaterEqual(module.JOB_TIMEOUT, 300)
        self.assertLess(module.JOB_TIMEOUT + 2 * module.CLEANUP_TIMEOUT, runner)

    def test_container_is_hardened_and_secrets_go_only_through_the_process_environment(self):
        self.hook()
        argv, kwargs = next(call for call in self.calls if call[0][1] == 'run')
        joined = ' '.join(argv)
        for option in ('--rm', '--pull never', '--network auth-net', '--read-only', '--cap-drop ALL',
                       '--security-opt no-new-privileges', '--memory 512m', '--name uye-keycloak-config'):
            self.assertIn(option, joined)
        for name, value in SECRETS.items():
            self.assertIn(f'--env {name} ', joined)
            self.assertNotIn(value, joined)
            self.assertEqual(kwargs['env'][name], value)
        self.assertNotIn('-v', argv)
        self.assertNotIn('--privileged', argv)
        self.assertNotIn(SECRETS['UYE_CONFIG_CLIENT_SECRET'], self.marker.read_text())

    def test_failure_text_never_repeats_foreign_output_or_secrets(self):
        self.job = subprocess.CompletedProcess(
            [], 1, 'keycloak-config: safe\nERROR body=x\nkeycloak-config: leak ' + '2' * 64 + '\n')
        with self.assertRaisesRegex(module.SyncError, 'last message: safe$'):
            self.hook()

    def test_invalid_state_never_runs_a_container(self):
        for text in ('{', '[]', '{}', '{"digests": {"keycloak-config": "latest"}}',
                     '{"digests": {"keycloak-config": 1}}', '{"digests": {"keycloak": "' + DA + '"}}'):
            with self.subTest(text):
                self.state.write_text(text)
                with self.assertRaises(module.SyncError):
                    self.hook()
        self.state.unlink()
        with patch.object(module, 'trusted_file', side_effect=lambda path: Path(path).lstat()):
            with self.assertRaisesRegex(module.SyncError, 'no accepted release'):
                self.hook()
        self.assertEqual(self.calls, [])

    def test_state_and_secrets_must_be_trusted(self):
        link = self.root / 'link'
        link.symlink_to(self.state)
        for path in (link, self.state):  # the test file is not owned by root
            with self.subTest(path), self.assertRaisesRegex(module.SyncError, 'unsafe trusted path'):
                REAL_TRUSTED(path)

    def test_invalid_job_environment_never_runs_a_container(self):
        good = self.env.read_text()
        for text in ('', good.replace('1' * 64, '"' + '1' * 64 + '"'), good + 'DOCKER_HOST=tcp://x\n',
                     good + 'GRAFANA_CLIENT_SECRET=' + '3' * 64 + '\n', good.replace('uye-bootstrap', '--x')):
            with self.subTest(text):
                self.env.write_text(text)
                with self.assertRaises(module.SyncError) as caught:
                    self.hook()
                self.assertNotIn('1' * 64, str(caught.exception))
        self.env.write_text(good)
        self.env.chmod(0o640)
        with self.assertRaisesRegex(module.SyncError, 'readable by others'):
            self.hook()
        self.assertEqual(self.calls, [])

    def test_create_admin_passes_the_person_by_environment_and_keeps_the_marker(self):
        self.hook()
        before = self.marker.read_text()
        self.calls.clear()
        self.job = subprocess.CompletedProcess([], 0, 'keycloak-config: master: user created; x\nother\n')
        self.assertEqual(self.hook('create-admin', stdin='\n'.join(PERSON) + '\n'), 'master: user created; x\n')
        argv, kwargs = next(call for call in self.calls if call[0][1] == 'run')
        self.assertEqual(argv[-1], 'create-admin')
        for value in (*PERSON, *SECRETS.values()):
            self.assertNotIn(value, argv)
        self.assertEqual(kwargs['env']['UYE_ADMIN_TEMP_PASSWORD'], PERSON[2])
        self.assertNotIn('GRAFANA_CLIENT_SECRET', kwargs['env'])
        self.assertEqual(self.marker.read_text(), before)

    def test_create_admin_rejects_bad_input_without_repeating_it(self):
        name, email, password = PERSON
        for text in ('', f'{name}\n{email}\n', f'{name}\n{email}\n{password}\nextra\n', f'Bad Name\n{email}\n{password}',
                     f'{name}\nnot-an-email\n{password}', f'{name}\n{email}\nshort', f'{name}\n{email}\n{email}'):
            with self.subTest(text), self.assertRaises(module.SyncError) as caught:
                self.hook('create-admin', stdin=text)
            for value in PERSON:
                self.assertNotIn(value, str(caught.exception))
        with self.assertRaisesRegex(module.SyncError, 'unknown command'):
            self.hook('apply')
        self.assertEqual(self.calls, [])

    def test_invite_passes_the_person_by_environment_and_keeps_the_marker(self):
        self.hook()
        before = self.marker.read_text()
        self.job = subprocess.CompletedProcess([], 0, 'keycloak-config: uye: invitation sent\nother\n')
        for text in (GUEST, f'{GUEST}\n', f' {GUEST} \n\n'):
            with self.subTest(text):
                self.calls.clear()
                self.assertEqual(self.hook('invite', stdin=text), 'uye: invitation sent\n')
                argv, kwargs = next(call for call in self.calls if call[0][1] == 'run')
                self.assertEqual(argv[-2:], ['ghcr.io/uye-ltd/keycloak-config@' + DA, 'invite'])
                for value in (GUEST, *SECRETS.values()):
                    self.assertNotIn(value, argv)
                self.assertEqual({k: v for k, v in kwargs['env'].items() if k.startswith(('UYE_', 'KC_', 'GRAFANA_', 'LEXIKON_'))},
                                 {'UYE_CONFIG_CLIENT_SECRET': '2' * 64, 'UYE_INVITE_EMAIL': GUEST})
        self.assertEqual(self.marker.read_text(), before)

    def test_invite_rejects_bad_input_without_repeating_it(self):
        for text in ('', '\n', 'not-an-email', f'{GUEST} x@example.com', f'{GUEST}\nextra', f'bad\x07{GUEST}'):
            with self.subTest(text), self.assertRaises(module.SyncError) as caught:
                self.hook('invite', stdin=text)
            self.assertNotIn(GUEST, str(caught.exception))
        self.assertEqual(self.calls, [])


class PlaybookTest(unittest.TestCase):
    def test_administrator_inputs_are_prompted_and_never_logged(self):
        play = yaml.safe_load((ROOT / 'playbooks/keycloak.yml').read_text())[1]
        prompts = {item['name']: item for item in play['vars_prompt']}
        self.assertTrue(prompts['keycloak_admin_password']['private'])
        self.assertTrue(all(item['unsafe'] for item in prompts.values()))
        users = [task for task in play['tasks'] if 'keycloak_admin_' in json.dumps(task['ansible.builtin.command']
                 if 'ansible.builtin.command' in task else {})]
        self.assertEqual(len(users), 1)
        self.assertTrue(users[0]['no_log'])
        self.assertTrue(users[0]['vars']['ansible_pipelining'])
        self.assertNotIn('keycloak_admin_', json.dumps(users[0]['ansible.builtin.command']['argv']))

    def test_invited_person_is_prompted_and_never_logged(self):
        text = (ROOT / 'playbooks/keycloak-invite.yml').read_text()
        play = yaml.safe_load(text)[0]
        self.assertTrue(all(item['unsafe'] for item in play['vars_prompt']))
        self.assertEqual([item['name'] for item in play['vars_prompt']], ['keycloak_invite_email'])
        command = [task for task in play['tasks'] if 'ansible.builtin.command' in task]
        self.assertEqual(len(command), 1)
        self.assertTrue(command[0]['no_log'])
        self.assertTrue(command[0]['vars']['ansible_pipelining'])
        self.assertNotIn('keycloak_invite_', json.dumps(command[0]['ansible.builtin.command']['argv']))
        # Elsewhere only the emptiness of the address is tested.
        others = json.dumps([task for task in play['tasks'] if task is not command[0]])
        self.assertEqual(re.findall(r'keycloak_invite_\w+[^"]*', others), ['keycloak_invite_email | length > 0'])

    def test_config_job_and_uye_gate_get_the_same_client_secrets(self):
        tasks = yaml.safe_load((ROOT / 'roles/uye_deploy/tasks/keycloak.yml').read_text())
        expression = next(task for task in tasks if task.get('ansible.builtin.include_tasks') == 'seed-env.yml')['vars'][
            'uye_deploy_secret_env_keys'].strip()[2:-2]
        env = jinja2.Environment()
        env.filters.update(bool=bool, ternary=lambda value, yes, no: yes if value else no)
        flags = {'UYEPRESS_CLIENT_SECRET': 'uye_deploy_uyepress_keycloak_login', 'UYERADIO_CLIENT_SECRET': 'uye_deploy_uyeradio_enabled',
                 'UYECAST_CLIENT_SECRET': 'uye_deploy_uyecast_enabled',
                 'UYECAT_CLIENT_SECRET': 'uye_deploy_uyecat_enabled'}
        self.assertEqual(set(flags), set(module.OPTIONAL_SECRET_KEYS))
        for wanted in ((), *((name,) for name in flags), tuple(flags)):
            with self.subTest(wanted):
                seeded = env.compile_expression(expression)(**{flag: name in wanted for name, flag in flags.items()})
                self.assertEqual({'GRAFANA_CLIENT_SECRET', *seeded}, {*module.SECRET_KEYS, *wanted})
        for name, flag in flags.items():
            remove = [task for task in tasks if task.get('ansible.builtin.lineinfile', {}).get('state') == 'absent'
                      and task['ansible.builtin.lineinfile']['regexp'] == f'^{name}=']
            self.assertEqual([(task['when'], task['no_log']) for task in remove], [(f'not {flag} | bool', True)])
        gate = (ROOT / 'roles/uye_deploy/tasks/uye-gate.yml').read_text()
        for name in ('LEXIKON_CLIENT_SECRET', *module.OPTIONAL_SECRET_KEYS):
            self.assertIn(f'^{name}=([0-9a-f]{{64}})$', gate)
        self.assertIn('uye_deploy_keycloak_config_env_path', gate)

    def test_optional_keys_are_off_by_default_and_their_secrets_come_from_the_keychain(self):
        defaults = yaml.safe_load((ROOT / 'roles/uye_deploy/defaults/main.yml').read_text())
        tasks = yaml.safe_load((ROOT / 'roles/uye_deploy/tasks/keycloak.yml').read_text())
        features = next(task['loop'] for task in tasks if task.get('ansible.builtin.include_tasks') == 'keycloak-optional.yml')
        self.assertEqual([(f['public'], f['secret']) for f in features], list(module.OPTIONAL_PAIRS))
        play = yaml.safe_load((ROOT / 'playbooks/keycloak.yml').read_text())[0]
        read = next(task for task in play['pre_tasks'] if 'security' in task.get('ansible.builtin.command', {}).get('argv', []))
        self.assertTrue(read['no_log'])
        self.assertEqual(read['delegate_to'], 'localhost')
        self.assertFalse(read['become'])
        self.assertEqual([item['name'] for item in read['loop']], [f['item'] for f in features])
        for feature in features:
            name = re.fullmatch(r'{{ (\w+) }}', feature['public_value'])[1]
            self.assertEqual((defaults[name], defaults['uye_deploy_keycloak_' + feature['secret'].lower()]), ('', ''))

    def test_group_is_disabled_by_default(self):
        defaults = yaml.safe_load((ROOT / 'roles/uye_deploy/defaults/main.yml').read_text())
        self.assertFalse(defaults['uye_deploy_keycloak_enabled'])


if __name__ == '__main__':
    unittest.main()
