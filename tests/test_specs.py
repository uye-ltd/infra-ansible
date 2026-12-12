"""Reject privilege and mutable checkout regressions in Ansible-owned Compose specs."""
import importlib.machinery
import importlib.util
import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import jinja2
import yaml

ROOT = Path(__file__).resolve().parents[1]
ROLE = ROOT / 'roles/uye_deploy'
COMPOSE = ROLE / 'files/compose'
TEMPLATES = ROLE / 'templates/compose'
EXECUTOR = ROLE / 'files/uye-deploy'
loader = importlib.machinery.SourceFileLoader('uye_deploy_specs', str(EXECUTOR))
spec = importlib.util.spec_from_loader(loader.name, loader)
executor = importlib.util.module_from_spec(spec)
loader.exec_module(executor)

# manifest -> (service, project)
EXPECTED = {
    'edge.yml': ('nginx', 'infra-edge'),
    'portainer.yml': ('portainer', 'infra-portainer'),
    'postgres.yml': ('postgres', 'infra-postgres'),
    'postgres-backup.yml': ('postgres-backup', 'infra-postgres'),
    'prometheus.yml': ('prometheus', 'infra-observability'),
    'loki.yml': ('loki', 'infra-observability'),
    'tempo.yml': ('tempo', 'infra-observability'),
    'grafana.yml': ('grafana', 'infra-observability'),
    'grafana-mcp.yml': ('grafana-mcp', 'infra-observability'),
    'docker-proxy.yml': ('docker-proxy', 'infra-telemetry'),
    'alloy-gateway.yml': ('alloy-gateway', 'infra-telemetry'),
    'docker-stats.yml': ('docker-stats', 'infra-telemetry'),
    'alloy-node.yml': ('alloy-node', 'infra-telemetry'),
    'mongo-backup.yml': ('mongo-backup', 'infra-mongodb'),
    'rabbitmq.yml': ('rabbitmq', 'infra-rabbitmq'),
}
TELEMETRY = {'docker-proxy.yml', 'alloy-gateway.yml', 'docker-stats.yml', 'alloy-node.yml'}
# Host access is allowed only where the service cannot work without it, and only read-only.
ALLOWED_BINDS = {
    'docker-proxy.yml': {'/var/run/docker.sock'},
    'alloy-node.yml': {'/proc', '/sys', '/', '/var/log/journal'},
}
NETWORK_MODE = {'edge.yml': 'host', 'alloy-node.yml': 'host', 'docker-proxy.yml': 'none'}
CAP_ADD = {'edge.yml': {'NET_BIND_SERVICE', 'CHOWN', 'SETUID', 'SETGID'}}
PID_HOST = {'alloy-node.yml'}
GIDS = {'uye_deploy_docker_gid': '988', 'uye_deploy_journal_gid': '101'}
MONGO_IMAGE = 'ghcr.io/uye-ltd/mongodb@sha256:' + 'a' * 64


def render(template, **values):
    env = jinja2.Environment(undefined=jinja2.StrictUndefined, keep_trailing_newline=True)
    env.filters['to_nice_json'] = lambda value, indent=4: json.dumps(value, indent=indent, sort_keys=True)
    return env.from_string(template.read_text()).render(ansible_managed='Ansible managed', **values)


def compose_config(project, path):
    result = subprocess.run(
        ['docker', 'compose', '--project-name', project, '-f', str(path),
         'config', '--format', 'json', '--no-env-resolution'],
        capture_output=True, text=True, check=True)
    return json.loads(result.stdout)


class TrustedSpecsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.rendered = Path(self.tmp.name)

    def manifest(self, filename):
        if filename in TELEMETRY:
            path = self.rendered / filename
            path.write_text(render(TEMPLATES / (filename + '.j2'), **GIDS))
            return path
        return COMPOSE / filename

    def test_every_static_and_template_manifest_is_covered(self):
        present = {p.name for p in COMPOSE.glob('*.yml')} | {p.name[:-3] for p in TEMPLATES.glob('*.yml.j2')}
        self.assertEqual(present - {'mongodb.yml'}, set(EXPECTED))

    def test_executor_manifests_keep_the_placeholder_rule(self):
        for filename in EXPECTED:
            with self.subTest(filename=filename):
                text = self.manifest(filename).read_text()
                self.assertEqual(text.count('__UYE_VERIFIED_IMAGE__'), 1)
                self.assertNotIn('${', text)

    def test_fixed_specs_have_no_build_or_unapproved_host_access(self):
        for filename, (service_name, project) in EXPECTED.items():
            with self.subTest(filename=filename):
                services = compose_config(project, self.manifest(filename))['services']
                self.assertEqual(set(services), {service_name})
                service = services[service_name]
                self.assertEqual(service['image'], '__UYE_VERIFIED_IMAGE__')
                self.assertNotIn('build', service)
                self.assertNotIn('depends_on', service)
                self.assertFalse(service.get('privileged', False))
                self.assertEqual(service.get('pid'), 'host' if filename in PID_HOST else None)
                self.assertNotIn('devices', service)
                self.assertEqual(service.get('network_mode'), NETWORK_MODE.get(filename))
                self.assertEqual(set(service.get('cap_add', [])), CAP_ADD.get(filename, set()))
                binds = [mount for mount in service.get('volumes', []) if mount['type'] == 'bind']
                self.assertEqual({mount['source'] for mount in binds}, ALLOWED_BINDS.get(filename, set()))
                self.assertTrue(all(mount.get('read_only') for mount in binds))
                for mount in service.get('volumes', []):
                    if filename != 'docker-proxy.yml':
                        self.assertNotIn('docker.sock', json.dumps(mount))
                    self.assertNotIn('/home/ghrunner', json.dumps(mount))
                self.assertNotIn('DOCKER_HOST', service.get('environment', {}))

    def test_resources_are_external_with_stable_names(self):
        for filename, (_, project) in EXPECTED.items():
            with self.subTest(filename=filename):
                config = compose_config(project, self.manifest(filename))
                for kind in ('volumes', 'networks'):
                    for name, value in config.get(kind, {}).items():
                        self.assertTrue(value.get('external'), f'{kind}.{name} must be external')

    def test_telemetry_templates_render_host_gids(self):
        proxy = compose_config('infra-telemetry', self.manifest('docker-proxy.yml'))['services']['docker-proxy']
        node = compose_config('infra-telemetry', self.manifest('alloy-node.yml'))['services']['alloy-node']
        self.assertEqual(proxy['group_add'], ['988'])
        self.assertEqual(node['group_add'], ['101'])

    def test_grafana_secrets_come_from_executor_environment(self):
        config = compose_config('infra-observability', COMPOSE / 'grafana.yml')
        self.assertEqual({name: value['environment'] for name, value in config['secrets'].items()},
                         {'grafana_admin_password': 'GRAFANA_ADMIN_PASSWORD',
                          'grafana_secret_key': 'GRAFANA_SECRET_KEY'})
        self.assertNotIn('GRAFANA_ADMIN_PASSWORD', config['services']['grafana'].get('environment', {}))

    def test_mongod_template_pins_digest_and_keeps_password_out_of_environment(self):
        path = self.rendered / 'mongodb.yml'
        path.write_text(render(TEMPLATES / 'mongodb.yml.j2', uye_deploy_mongodb_image=MONGO_IMAGE,
                               uye_deploy_mongodb_root_user='root'))
        self.assertNotIn('${', path.read_text())
        service = compose_config('infra-mongodb', path)['services']['mongodb']
        self.assertEqual(service['image'], MONGO_IMAGE)
        self.assertNotIn('MONGO_INITDB_ROOT_PASSWORD', service['environment'])
        self.assertEqual(service['environment']['MONGO_INITDB_ROOT_PASSWORD_FILE'], '/run/secrets/mongo_root_password')
        self.assertIn('--keyFile', service['command'])
        self.assertFalse(any(mount['type'] == 'bind' for mount in service['volumes']))

    def test_rabbitmq_keeps_pinned_hostname(self):
        service = compose_config('infra-rabbitmq', COMPOSE / 'rabbitmq.yml')['services']['rabbitmq']
        self.assertEqual(service['hostname'], 'rabbitmq')
        self.assertEqual(service['container_name'], 'rabbitmq')


class TargetsTemplateTest(unittest.TestCase):
    def groups(self, **flags):
        catalog = yaml.safe_load((ROLE / 'vars/main.yml').read_text())
        order = ['postgres', 'observability', 'telemetry', 'mongodb', 'rabbitmq']
        active = [catalog[f'uye_deploy_group_{name}'] for name in order if flags.get(name)]
        active += [catalog['uye_deploy_group_edge'], catalog['uye_deploy_group_portainer']]
        return json.loads(render(ROLE / 'templates/targets.json.j2', uye_deploy_active_groups=active))

    def test_all_groups_render_in_reconcile_order_and_pass_allowlist(self):
        targets = self.groups(postgres=True, observability=True, telemetry=True, mongodb=True, rabbitmq=True)
        self.assertEqual([group['name'] for group in targets['groups']],
                         ['infra-postgres', 'infra-observability', 'infra-telemetry', 'infra-mongodb',
                          'infra-rabbitmq', 'infra-edge', 'infra-portainer'])
        with patch.object(executor, 'read_json', return_value=targets), patch.object(executor, 'trusted'):
            self.assertEqual(len(executor.allowlist()), 7)
        for group in targets['groups']:
            for item in group['images']:
                self.assertEqual(set(item) - {'secrets'}, {'key', 'repo', 'project', 'service', 'manifest', 'health'})
                name = Path(item['manifest']).name
                self.assertTrue((COMPOSE / name).exists() or (TEMPLATES / (name + '.j2')).exists(), name)

    def test_secrets_are_declared_per_image(self):
        targets = self.groups(postgres=True, observability=True)
        secrets = {item['key']: item.get('secrets') for group in targets['groups'] for item in group['images']}
        self.assertEqual(secrets['postgres'], {'POSTGRES_PASSWORD': '/etc/uye-deploy/secrets/postgres-superuser'})
        self.assertEqual(secrets['pg-backup'], {'POSTGRES_PASSWORD': '/etc/uye-deploy/secrets/postgres-superuser'})
        self.assertEqual(set(secrets['grafana']), {'GRAFANA_ADMIN_PASSWORD', 'GRAFANA_SECRET_KEY'})
        self.assertIsNone(secrets['prometheus'])

    def test_disabled_groups_are_absent_and_vault_is_gone(self):
        targets = self.groups()
        self.assertEqual([group['name'] for group in targets['groups']], ['infra-edge', 'infra-portainer'])
        self.assertNotIn('vault', (ROLE / 'vars/main.yml').read_text().lower())


if __name__ == '__main__':
    unittest.main()
