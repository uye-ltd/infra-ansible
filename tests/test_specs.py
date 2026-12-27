"""Reject privilege and mutable checkout regressions in Ansible-owned Compose specs."""
import base64
import hashlib
import importlib.machinery
import importlib.util
import json
import os
import re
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
    'pgbouncer.yml': ('pgbouncer', 'infra-postgres'),
    'uye-mail.yml': ('uye-mail', 'uye-mail'),
    'uye-mail-server.yml': ('uye-mail-server', 'uye-mail-server'),
    'keycloak.yml': ('keycloak', 'infra-keycloak'),
    'prometheus.yml': ('prometheus', 'infra-observability'),
    'loki.yml': ('loki', 'infra-observability'),
    'tempo.yml': ('tempo', 'infra-observability'),
    'grafana.yml': ('grafana', 'infra-observability'),
    'alertmanager.yml': ('alertmanager', 'infra-observability'),
    'docker-proxy.yml': ('docker-proxy', 'infra-telemetry'),
    'alloy-gateway.yml': ('alloy-gateway', 'infra-telemetry'),
    'docker-stats.yml': ('docker-stats', 'infra-telemetry'),
    'alloy-node.yml': ('alloy-node', 'infra-telemetry'),
    'mongo-backup.yml': ('mongo-backup', 'infra-mongodb'),
    'rabbitmq.yml': ('rabbitmq', 'infra-rabbitmq'),
    'uyepress-server.yml': ('uyepress-server', 'uyepress'),
    'uyepress-client.yml': ('uyepress-client', 'uyepress'),
    'uyeradio-icecast.yml': ('uyeradio-icecast', 'uyeradio'),
    'uyeradio-server.yml': ('uyeradio-server', 'uyeradio'),
    'uyeradio-liquidsoap.yml': ('uyeradio-liquidsoap', 'uyeradio'),
    'uyeradio-client.yml': ('uyeradio-client', 'uyeradio'),
    'uyecast-server.yml': ('uyecast-server', 'uyecast'),
    'uyecast-client.yml': ('uyecast-client', 'uyecast'),
    'uyecat-server.yml': ('uyecat-server', 'uyecat'),
    'uyecat-worker.yml': ('uyecat-worker', 'uyecat'),
    'uyecat-client.yml': ('uyecat-client', 'uyecat'),
    'tg-alerter.yml': ('tg-alerter', 'tg-alerter'),
    'proxy-service.yml': ('proxy-service', 'proxy-service'),
    'trawl.yml': ('trawl', 'infra-trawl'),
    'uye-gate.yml': ('uye-gate', 'uye-gate'),
    'filebrowser.yml': ('filebrowser', 'filebrowser'),
    'lexikon-backend.yml': ('backend', 'lexikon'),
    'lexikon-web.yml': ('web', 'lexikon'),
    'shm-api.yml': ('api', 'shm'),
    'shm-web.yml': ('web', 'shm'),
    'navidrome-static.yml': ('static', 'navidrome-hub'),
    'navidrome.yml': ('navidrome', 'navidrome-hub'),
    'plex.yml': ('plex', 'plex-hub'),
    'plex-exporter.yml': ('exporter', 'plex-hub'),
}
TELEMETRY = {'docker-proxy.yml', 'alloy-gateway.yml', 'docker-stats.yml', 'alloy-node.yml'}
# Host access is limited to the required mounts for each service.
ALLOWED_BINDS = {
    'pgbouncer.yml': {'/etc/uye-deploy/secrets/pgbouncer'},
    'uye-mail.yml': {'/etc/uye-deploy/secrets/uye-mail'},
    'uye-mail-server.yml': {'/etc/uye-deploy/secrets/uye-mail-server'},
    'filebrowser.yml': {'/data', '/var/lib/filebrowser/database'},
    'docker-proxy.yml': {'/var/run/docker.sock'},
    'alloy-node.yml': {'/proc', '/sys', '/', '/var/log/journal'},
    'shm-api.yml': {'/home/rwrotson/shm/config', '/home/rwrotson/shm/data/shm', '/home/rwrotson/shm/data/shm-demo'},
    'navidrome.yml': {'/home/rwrotson/navidrome-hub/data', '/data/russian_ark', '/data/terra_incognita',
                      '/data/.navidrome-backups'},
    'plex.yml': {'/data/russian_ark', '/data/terra_incognita'},
    'plex-exporter.yml': {'/etc/uye-deploy/secrets/plex'},
    'uyeradio-server.yml': {'/etc/uye-deploy/uyeradio'},
    'uyeradio-liquidsoap.yml': {'/etc/uye-deploy/uyeradio'},
}
WRITABLE_BINDS = {
    'filebrowser.yml': {'/srv', '/database'},
    'shm-api.yml': {'/app/data/shm', '/app/data/shm-demo'},
    'navidrome.yml': {'/data', '/backups'},
}
NETWORK_MODE = {'edge.yml': 'host', 'alloy-node.yml': 'host', 'docker-proxy.yml': 'none'}
CAP_ADD = {'edge.yml': {'NET_BIND_SERVICE', 'CHOWN', 'SETUID', 'SETGID'},
           'uye-mail.yml': {'DAC_OVERRIDE', 'SETUID', 'SETGID'},
           'uye-mail-server.yml': {'CHOWN', 'DAC_OVERRIDE', 'FOWNER', 'KILL', 'SETGID', 'SETUID'},
           'plex.yml': {'CHOWN', 'DAC_OVERRIDE', 'KILL', 'SETGID', 'SETUID'},
           'uyepress-client.yml': {'NET_BIND_SERVICE', 'CHOWN', 'SETUID', 'SETGID'},
           'uyeradio-client.yml': {'NET_BIND_SERVICE', 'CHOWN', 'SETUID', 'SETGID'}}
PID_HOST = {'alloy-node.yml'}
# What tasks/postgres-offsite-check.yml accepts.
OFFSITE = {
    'uye_deploy_postgres_offsite': True,
    'uye_deploy_postgres_offsite_endpoint': 'https://s3.example.org:8443',
    'uye_deploy_postgres_offsite_bucket': 'postgres-backups',
    'uye_deploy_postgres_offsite_region': '',
    'uye_deploy_postgres_offsite_prefix': '',
    'uye_deploy_postgres_offsite_age_recipient': 'age1pq1' + 'q' * 1952,
}
VARS = yaml.safe_load((ROLE / 'vars/main.yml').read_text())
DEFAULTS = yaml.safe_load((ROLE / 'defaults/main.yml').read_text())
GIDS = {'uye_deploy_docker_gid': '988', 'uye_deploy_journal_gid': '101'}
MONGO_IMAGE = 'ghcr.io/uye-ltd/mongodb@sha256:' + 'a' * 64


def render(template, **values):
    env = jinja2.Environment(undefined=jinja2.StrictUndefined, keep_trailing_newline=True)
    env.filters['to_nice_json'] = lambda value, indent=4: json.dumps(value, indent=indent, sort_keys=True)
    return env.from_string(template.read_text()).render(ansible_managed='Ansible managed', **values)


def render_backup(offsite):
    """postgres-backup.yml as Ansible renders it: with trim_blocks."""
    env = jinja2.Environment(undefined=jinja2.StrictUndefined, keep_trailing_newline=True, trim_blocks=True)
    values = OFFSITE if offsite else {'uye_deploy_postgres_offsite': False}
    return env.from_string((TEMPLATES / 'postgres-backup.yml.j2').read_text()).render(**values)


def render_uyepress(login, trawl=False):
    """uyepress-server.yml as Ansible renders it: with trim_blocks."""
    env = jinja2.Environment(undefined=jinja2.StrictUndefined, keep_trailing_newline=True, trim_blocks=True)
    env.filters['bool'] = bool
    return env.from_string((TEMPLATES / 'uyepress-server.yml.j2').read_text()).render(
        uye_deploy_uyepress_keycloak_login=login, uye_deploy_trawl_enabled=trawl)


def render_uyeradio(service, music=(), channels='{}\n'):
    """uyeradio-server.yml or -liquidsoap.yml as Ansible renders them: with trim_blocks."""
    env = jinja2.Environment(undefined=jinja2.StrictUndefined, keep_trailing_newline=True, trim_blocks=True)
    env.filters['basename'] = os.path.basename
    env.filters['hash'] = lambda value, kind: hashlib.new(kind, value.encode()).hexdigest()
    return env.from_string((TEMPLATES / f'uyeradio-{service}.yml.j2').read_text()).render(
        uye_deploy_uyeradio_config_dir=VARS['uye_deploy_uyeradio_config_dir'],
        uye_deploy_uyeradio_music_paths=music, uye_deploy_uyeradio_channels=channels)


def render_uyecat(service, trawl=False):
    """uyecat-server.yml or -worker.yml as Ansible renders them: with trim_blocks."""
    env = jinja2.Environment(undefined=jinja2.StrictUndefined, keep_trailing_newline=True, trim_blocks=True)
    env.filters['bool'] = bool
    return env.from_string((TEMPLATES / f'uyecat-{service}.yml.j2').read_text()).render(uye_deploy_trawl_enabled=trawl)


def task_named(path, name):
    return next(task for task in yaml.safe_load((ROLE / path).read_text()) if task['name'] == name)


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
        if filename == 'shm-api.yml':
            path = self.rendered / filename
            mounts = [
                {'source': '/home/rwrotson/shm/config', 'target': '/app/config', 'read_only': True},
                {'source': '/home/rwrotson/shm/data/shm', 'target': '/app/data/shm', 'read_only': False},
                {'source': '/home/rwrotson/shm/data/shm-demo', 'target': '/app/data/shm-demo', 'read_only': False},
            ]
            path.write_text(render(TEMPLATES / 'shm-api.yml.j2', uye_deploy_shm_api_mounts=mounts))
            return path
        if filename == 'postgres-backup.yml':
            path = self.rendered / filename
            path.write_text(render_backup(offsite=False))
            return path
        if filename == 'uyepress-server.yml':
            path = self.rendered / filename
            path.write_text(render_uyepress(login=False))
            return path
        if filename in ('uyeradio-server.yml', 'uyeradio-liquidsoap.yml'):
            path = self.rendered / filename
            path.write_text(render_uyeradio(filename[len('uyeradio-'):-len('.yml')]))
            return path
        if filename == 'uyecast-server.yml':
            path = self.rendered / filename
            path.write_text(render(TEMPLATES / 'uyecast-server.yml.j2'))
            return path
        if filename in ('uyecat-server.yml', 'uyecat-worker.yml'):
            path = self.rendered / filename
            path.write_text(render_uyecat(filename[len('uyecat-'):-len('.yml')]))
            return path
        if filename == 'pgbouncer.yml':
            path = self.rendered / filename
            path.write_text(render(TEMPLATES / 'pgbouncer.yml.j2', uye_deploy_pgbouncer_group={'gid': 989}))
            return path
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
                for mount in binds:
                    writable = mount['target'] in WRITABLE_BINDS.get(filename, set())
                    self.assertEqual(mount.get('read_only', False), not writable)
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

    def test_filebrowser_is_confined(self):
        service = compose_config('filebrowser', self.manifest('filebrowser.yml'))['services']['filebrowser']
        self.assertEqual(service['user'], '1000:1000')
        self.assertTrue(service['read_only'])
        self.assertEqual(service['cap_drop'], ['ALL'])
        self.assertEqual(service['security_opt'], ['no-new-privileges:true'])
        # Navidrome backups are in the served directory and readable by uid 1000.
        self.assertIn('/data/.navidrome-backups', ALLOWED_BINDS['navidrome.yml'])
        hidden = [mount.split(':')[0] for mount in service['tmpfs']]
        self.assertIn('/srv/.navidrome-backups', hidden)
        # The mail backups are for root only; the mount also hides their names.
        self.assertIn('target=$disk/.mail-backups\n', (ROLE / 'files/uye-mail-server-backup').read_text())
        self.assertIn('/srv/.mail-backups', hidden)
        self.assertEqual([(p['host_ip'], p['published'], p['target']) for p in service['ports']],
                         [('127.0.0.1', '3001', 8080)])
        for mount in service['volumes']:
            # A missing host directory must stop the start, not appear as an empty one.
            self.assertFalse(mount['bind'].get('create_host_path', False), mount['source'])

    def test_filebrowser_database_is_ready_before_the_allowlist(self):
        names = [task['name'] for task in yaml.safe_load((ROLE / 'tasks/main.yml').read_text())]
        self.assertLess(names.index('Prepare the filebrowser database when enabled'),
                        names.index('Install executor allowlist'))

    def test_pgbouncer_secret_mount_and_port_are_private(self):
        service = compose_config('infra-postgres', self.manifest('pgbouncer.yml'))['services']['pgbouncer']
        self.assertNotIn('ports', service)
        self.assertNotIn('secrets', service)
        self.assertEqual(service['group_add'], ['989'])
        self.assertEqual(service['volumes'][0]['target'], '/run/pgbouncer-auth')
        self.assertFalse(service['volumes'][0]['bind']['create_host_path'])

    def test_postgres_backup_without_offsite_settings_is_not_recreated(self):
        """The text the server had before offsite copies existed; any other text restarts the container."""
        self.assertEqual(render_backup(offsite=False), '''services:
  postgres-backup:
    image: __UYE_VERIFIED_IMAGE__
    restart: unless-stopped
    environment:
      PGHOST: postgres
      PGUSER: postgres
      BACKUP_CRON: "0 3 * * *"
      RETENTION_DAYS: "14"
      BACKUP_ON_START: "0"
    volumes: [postgres-backups:/backups]
    secrets:
      - source: superuser_password
        target: superuser_password
        mode: "0400"
    networks: [postgres-net]
secrets:
  superuser_password:
    environment: POSTGRES_PASSWORD
volumes:
  postgres-backups:
    external: true
    name: infra-postgres_postgres-backups
networks:
  postgres-net:
    external: true
    name: postgres-net
''')

    def test_postgres_backup_with_offsite_settings(self):
        path = self.rendered / 'postgres-backup.yml'
        path.write_text(render_backup(offsite=True))
        text = path.read_text()
        self.assertEqual(text.count('__UYE_VERIFIED_IMAGE__'), 1)
        self.assertNotIn('${', text)
        config = compose_config('infra-postgres', path)
        plain = compose_config('infra-postgres', self.manifest('postgres-backup.yml'))['services']['postgres-backup']
        service = config['services']['postgres-backup']
        added = {key: value for key, value in service['environment'].items() if key not in plain['environment']}
        self.assertEqual(added, {
            'OFFSITE_ENDPOINT': 'https://s3.example.org:8443', 'OFFSITE_BUCKET': 'postgres-backups',
            'OFFSITE_REGION': '', 'OFFSITE_PREFIX': '',
            'OFFSITE_AGE_RECIPIENT': OFFSITE['uye_deploy_postgres_offsite_age_recipient']})
        self.assertEqual(service['secrets'], plain['secrets'])
        # The key reaches the container only as a mounted file.
        bind = [mount for mount in service['volumes'] if mount['type'] == 'bind']
        self.assertEqual([(m['source'], m['target'], m['read_only']) for m in bind],
                         [(VARS['uye_deploy_postgres_offsite_secrets_path'], '/run/secrets/offsite', True)])
        self.assertEqual([m for m in service['volumes'] if m['type'] != 'bind'], plain['volumes'])
        # Postgres publishes a loopback port, so its network has a way out; the metrics network has none.
        self.assertEqual(set(service['networks']), {'postgres-net', 'telemetry-net'})
        self.assertNotIn('ports', service)
        self.assertEqual((service['expose'], service['labels']),
                         (['9188'], {'uye.telemetry.scrape': 'true', 'uye.telemetry.port': '9188'}))
        self.assertTrue(all(network['external'] for network in config['networks'].values()))

    def test_grafana_secrets_come_from_executor_environment(self):
        config = compose_config('infra-observability', COMPOSE / 'grafana.yml')
        self.assertEqual({name: value['environment'] for name, value in config['secrets'].items()},
                         {'grafana_admin_password': 'GRAFANA_ADMIN_PASSWORD',
                          'grafana_secret_key': 'GRAFANA_SECRET_KEY',
                          'grafana_oauth_client_secret': 'GRAFANA_OAUTH_CLIENT_SECRET',
                          'grafana_tg_alerter_secret': 'GRAFANA_TG_ALERTER_SECRET'})
        service = config['services']['grafana']
        for name, value in service['environment'].items():
            if name.endswith(('PASSWORD', 'SECRET', 'KEY')):
                self.fail(f'{name} must be a file')
            if name.endswith('__FILE'):
                self.assertIn(value.removeprefix('/run/secrets/'), {s['target'] for s in service['secrets']})
        self.assertEqual(len(service['secrets']), 4)
        self.assertEqual({(s['uid'], s['mode']) for s in service['secrets']}, {('472', '0400')})

    def test_grafana_reaches_keycloak_and_keeps_its_own_network(self):
        config = compose_config('infra-observability', COMPOSE / 'grafana.yml')
        self.assertEqual({config['networks'][n]['name'] for n in config['services']['grafana']['networks']},
                         {'observability-net', 'auth-net', 'tg-alerter-net'})
        catalog = yaml.safe_load((ROLE / 'vars/main.yml').read_text())
        grafana = next(i for i in catalog['uye_deploy_group_observability']['images'] if i['key'] == 'grafana')
        # One file feeds both sides, so the secrets cannot differ.
        self.assertEqual(grafana['secrets']['GRAFANA_OAUTH_CLIENT_SECRET'],
                         catalog['uye_deploy_keycloak_grafana_secret_path'])
        # Without Keycloak neither the network nor the secret exists.
        first = yaml.safe_load((ROLE / 'tasks/observability.yml').read_text())[0]
        self.assertEqual(first['ansible.builtin.assert']['that'], 'uye_deploy_keycloak_enabled | bool')
        # Keycloak's tasks create the secret before targets.json lists it for Grafana.
        names = [task['name'] for task in yaml.safe_load((ROLE / 'tasks/main.yml').read_text())]
        self.assertLess(names.index('Install Keycloak secrets when enabled'), names.index('Install executor allowlist'))

    def test_grafana_and_tg_alerter_share_one_secret_and_network(self):
        service = compose_config('tg-alerter', COMPOSE / 'tg-alerter.yml')['services']['tg-alerter']
        self.assertEqual(set(service['networks']), {'alerts', 'egress', 'telemetry'})
        self.assertNotIn('ports', service)
        self.assertEqual([f['path'] for f in service['env_file']], [VARS['uye_deploy_tg_alerter_env_path']])
        self.assertEqual(service['environment']['TG_ALERTER_HTTP_HOST'], '0.0.0.0')
        # The state outlives the container, on the only writable mount.
        self.assertTrue(service['read_only'])
        self.assertEqual([(m['source'], m['target']) for m in service['volumes']], [('data', '/data')])
        self.assertEqual(service['environment']['TG_ALERTER_STATE_PATH'], '/data/state.db')
        self.assertEqual(service['environment']['TG_ALERTER_TIMEZONE'], 'Europe/Moscow')
        # The heartbeat URL is a secret: it comes from the operator, never from the manifest.
        self.assertIn('TG_ALERTER_HEARTBEAT_URL', VARS['uye_deploy_tg_alerter_operator_keys'])
        self.assertNotIn('TG_ALERTER_HEARTBEAT_URL', service['environment'])
        networks = {r['name']: r for r in VARS['uye_deploy_networks']}
        # Grafana's network exists without tg-alerter, so Grafana starts without it.
        self.assertEqual((networks['tg-alerter-net']['owner'], networks['tg-alerter-net']['internal']),
                         ('infra-observability', True))
        self.assertFalse(networks['tg-alerter-egress']['internal'])
        grafana = next(i for i in VARS['uye_deploy_group_observability']['images'] if i['key'] == 'grafana')
        self.assertEqual(grafana['secrets']['GRAFANA_TG_ALERTER_SECRET'], VARS['uye_deploy_tg_alerter_webhook_secret_path'])
        seeded = task_named('tasks/observability.yml', 'Seed Grafana secrets once')['loop']
        self.assertIn('{{ uye_deploy_tg_alerter_webhook_secret_path }}', seeded)
        names = [task['name'] for task in yaml.safe_load((ROLE / 'tasks/main.yml').read_text())]
        self.assertLess(names.index('Install observability inputs when enabled'),
                        names.index('Install tg-alerter environment when enabled'))
        for task in yaml.safe_load((ROLE / 'tasks/tg-alerter.yml').read_text()):
            if re.search(r'slurp|tg_alerter_app_env|_alerter_secret \|', json.dumps(task)):
                self.assertIs(task.get('no_log'), True, task['name'])
        # The recreation of Grafana passes every secret of the executor.
        recreate = task_named('tasks/observability.yml', 'Recreate the deployed Grafana when its manifest changed')
        rendered = jinja2.Environment().from_string(recreate['vars']['uye_deploy_recreate_secret']).render(
            uye_deploy_group_observability=VARS['uye_deploy_group_observability'])
        self.assertEqual(rendered.split(), [f'{k}={v}' for k, v in grafana['secrets'].items()])

    def test_alertmanager_is_private_and_reads_the_shared_secret(self):
        config = compose_config('infra-observability', COMPOSE / 'alertmanager.yml')
        service = config['services']['alertmanager']
        self.assertNotIn('ports', service)
        self.assertEqual((service['cap_drop'], service['security_opt']), (['ALL'], ['no-new-privileges:true']))
        self.assertEqual({config['networks'][n]['name'] for n in service['networks']},
                         {'observability-net', 'tg-alerter-net'})
        self.assertEqual({name: value['environment'] for name, value in config['secrets'].items()},
                         {'grafana_tg_alerter_secret': 'GRAFANA_TG_ALERTER_SECRET'})
        self.assertEqual([(s['target'], s['uid'], s['mode']) for s in service['secrets']],
                         [('grafana_tg_alerter_secret', '65534', '0400')])
        item = next(i for i in VARS['uye_deploy_group_observability']['images'] if i['key'] == 'alertmanager')
        self.assertEqual(item['secrets'],
                         {'GRAFANA_TG_ALERTER_SECRET': VARS['uye_deploy_tg_alerter_webhook_secret_path']})
        recreate = task_named('tasks/observability.yml', 'Recreate the deployed Alertmanager when its manifest changed')
        rendered = jinja2.Environment().from_string(recreate['vars']['uye_deploy_recreate_secret']).render(
            uye_deploy_group_observability=VARS['uye_deploy_group_observability'])
        self.assertEqual(rendered.split(), [f'{k}={v}' for k, v in item['secrets'].items()])

    def test_uyecast_is_confined_and_publishes_loopback_only(self):
        services = {name: compose_config('uyecast', self.manifest(f'uyecast-{name}.yml'))
                    for name in ('server', 'client')}
        networks = {}
        for name, config in services.items():
            service = config['services'][f'uyecast-{name}']
            self.assertTrue(service['read_only'])
            self.assertEqual((service['cap_drop'], service['security_opt']), (['ALL'], ['no-new-privileges:true']))
            self.assertNotIn('healthcheck', service)  # the images have it
            self.assertNotIn('volumes', service)
            networks[name] = {config['networks'][n]['name'] for n in service['networks']}
        self.assertEqual(networks, {
            'client': {'uyecast-net', 'uyecast-public'},
            'server': {'uyecast-net', 'postgres-net', 'auth-net', 'gate-net', 'telemetry-net', 'rabbitmq-net'}})
        client = services['client']['services']['uyecast-client']
        self.assertEqual([(p['host_ip'], p['published'], p['target']) for p in client['ports']],
                         [('127.0.0.1', '8018', 8080)])
        self.assertEqual(client['environment'], {'API_UPSTREAM': 'http://uyecast-server:8030'})
        server = services['server']['services']['uyecast-server']
        self.assertNotIn('ports', server)
        self.assertEqual({k: v for k, v in server['labels'].items() if k.startswith('uye.telemetry.')}, {
            'uye.telemetry.scrape': 'true', 'uye.telemetry.port': '8030', 'uye.telemetry.job': 'uyecast'})
        self.assertEqual([f['path'] for f in server['env_file']], [VARS['uye_deploy_uyecast_env_path']])

    def test_uyecast_addresses_agree_and_the_catalogue_is_off_by_default(self):
        env, gate = VARS['uye_deploy_uyecast_managed_env'], VARS['uye_deploy_uye_gate_managed_env']
        self.assertEqual(json.loads(env['UYECAST_ALLOWED_HOSTS']), ['cast.uye.rocks', 'uyecast-server'])
        for name in ('ISSUER', 'INTERNAL_URL'):
            self.assertEqual(env[f'UYECAST_KEYCLOAK__{name}'], gate[f'APP_KEYCLOAK__{name}'])
        site = VARS['uye_deploy_uye_gate_uyecast_env']
        self.assertEqual({name.removeprefix('APP_SITES__UYECAST__'): value for name, value in site.items()}, {
            'HOST': 'cast.uye.rocks', 'UPSTREAM': 'http://uyecast-server:8030', 'CLIENT_ID': 'uyecast',
            'CLIENT_SECRET': '{{ uye_deploy_uye_gate_uyecast_secret }}', 'ACR_VALUES': '2',
            'MAX_BODY_BYTES': str(11 * 1024 ** 2)})
        self.assertIs(DEFAULTS['uye_deploy_uyecast_catalog_enabled'], False)
        self.assertNotIn('UYECAST_CATALOG__URL', env)
        self.assertTrue(VARS['uye_deploy_uyecast_catalog_env']['UYECAST_CATALOG__URL'].endswith('/uyecat'))
        catalog = task_named('tasks/uyecast.yml', 'Set or remove the catalogue of uyecast')
        self.assertEqual(catalog['ansible.builtin.blockinfile']['state'],
                         "{{ (uye_deploy_uyecast_catalog_enabled | bool) | ternary('present', 'absent') }}")
        for task in yaml.safe_load((ROLE / 'tasks/uyecast.yml').read_text()):
            if re.search(r'_password\b|slurp|managed_env|catalog_env', json.dumps(task)):
                self.assertIs(task.get('no_log'), True, task['name'])
        required = task_named('tasks/uyecast.yml', 'Require uyecast dependencies')['ansible.builtin.assert']['that']
        for group in ('postgres', 'keycloak', 'telemetry', 'lexikon', 'uye_gate', 'rabbitmq'):
            self.assertIn(f'uye_deploy_{group}_enabled | bool', required)
        # The identity the playbook verifies is the one the executor verifies.
        self.assertIn('https://github.com/{{ uye_deploy_uyecast_github_repo }}/.github/workflows/deploy.yml@refs/heads/main',
                      (ROOT / 'playbooks/uyecast.yml').read_text())
        self.assertEqual(VARS['uye_deploy_group_uyecast']['github_repo'], '{{ uye_deploy_uyecast_github_repo }}')
        self.assertIn('cast.uye.rocks', yaml.safe_load((ROOT / 'roles/edge/defaults/main.yml').read_text())['edge_cert_domains'])

    def uyecat(self, trawl=False):
        configs = {}
        for name in ('server', 'worker', 'client'):
            path = self.manifest(f'uyecat-{name}.yml')
            if trawl and name != 'client':
                path = self.rendered / f'uyecat-{name}-trawl.yml'
                path.write_text(render_uyecat(name, trawl=True))
            configs[name] = compose_config('uyecat', path)
        return ({name: c['services'][f'uyecat-{name}'] for name, c in configs.items()},
                {name: {c['networks'][n]['name'] for n in c['services'][f'uyecat-{name}']['networks']}
                 for name, c in configs.items()})

    def test_uyecat_is_confined_and_publishes_loopback_only(self):
        services, networks = self.uyecat()
        for name, limit in (('server', 512), ('worker', 2048), ('client', 128)):
            with self.subTest(name):
                service = services[name]
                self.assertTrue(service['read_only'])
                self.assertEqual((service['cap_drop'], service['security_opt']), (['ALL'], ['no-new-privileges:true']))
                self.assertEqual(int(service['mem_limit']), limit * 1024 ** 2)
                self.assertNotIn('volumes', service)
                self.assertNotIn('user', service)  # the images have their own
        self.assertEqual(networks, {
            'client': {'uyecat-net', 'uyecat-public'},
            'server': {'uyecat-net', 'uyecat-egress', 'postgres-net', 'auth-net', 'gate-net', 'telemetry-net'},
            'worker': {'uyecat-egress', 'postgres-net', 'telemetry-net', 'tg-alerter-net'}})
        declared = {r['name']: r for r in VARS['uye_deploy_networks']}
        self.assertEqual({name: declared[name]['internal'] for name in ('uyecat-net', 'uyecat-public', 'uyecat-egress')},
                         {'uyecat-net': True, 'uyecat-public': False, 'uyecat-egress': False})
        self.assertEqual([(p['host_ip'], p['published'], p['target']) for p in services['client']['ports']],
                         [('127.0.0.1', '8019', 8080)])
        self.assertEqual(services['client']['environment'], {'API_UPSTREAM': 'http://uyecat-server:8040'})
        self.assertFalse(services['server'].get('ports') or services['worker'].get('ports'))
        self.assertEqual((services['server']['command'], services['worker']['command']), (['serve'], ['worker']))
        self.assertNotIn('healthcheck', services['server'])  # the image has it
        self.assertEqual(services['worker']['healthcheck']['test'], ['CMD', 'uyecat', 'worker', '--check'])
        self.assertEqual((services['server']['stop_grace_period'], services['worker']['stop_grace_period']),
                         ('30s', '1m0s'))
        self.assertLess(int(services['worker']['environment']['UYECAT_WORKER_STOP_TIMEOUT']), 60)
        for name, port, job in (('server', '8040', 'uyecat'), ('worker', '8044', 'uyecat-worker')):
            self.assertEqual({k: v for k, v in services[name]['labels'].items() if k.startswith('uye.telemetry.')}, {
                'uye.telemetry.scrape': 'true', 'uye.telemetry.port': port, 'uye.telemetry.job': job})
        self.assertEqual(services['worker']['environment']['UYECAT_WORKER_METRICS_PORT'], '8044')

    def test_uyecat_worker_never_gets_the_owner_of_the_schema(self):
        services, _ = self.uyecat()
        files = {name: [f['path'] for f in services[name].get('env_file', [])] for name in services}
        shared, server = VARS['uye_deploy_uyecat_env_path'], VARS['uye_deploy_uyecat_server_env_path']
        self.assertEqual(files, {'server': [shared, server], 'worker': [shared], 'client': []})
        shared_env, server_env = VARS['uye_deploy_uyecat_managed_env'], VARS['uye_deploy_uyecat_server_managed_env']
        self.assertNotIn('uyecat_owner', json.dumps(shared_env))
        self.assertIn('uyecat_owner', server_env['UYECAT_DB_MIGRATION_URL'])
        self.assertTrue(server_env['UYECAT_DB_MIGRATION_URL'].startswith('postgresql+asyncpg://'))
        self.assertIn('@postgres:5432/', server_env['UYECAT_DB_MIGRATION_URL'])

    def test_uyecat_joins_trawl_only_while_it_is_on(self):
        services, networks = self.uyecat(trawl=True)
        for name in ('server', 'worker'):
            self.assertIn('trawl-net', networks[name])
            self.assertEqual(services[name]['environment']['UYECAT_BANDCAMP_TRAWL_URL'], 'http://trawl:8191')
        self.assertNotIn('UYECAT_BANDCAMP_TRAWL_URL', json.dumps(self.uyecat()[0]))

    def test_uyecat_addresses_agree_and_its_inputs_are_protected(self):
        shared, server = VARS['uye_deploy_uyecat_managed_env'], VARS['uye_deploy_uyecat_server_managed_env']
        gate = VARS['uye_deploy_uye_gate_managed_env']
        self.assertEqual(server['UYECAT_API_ALLOWED_HOSTS'].split(','), ['cat.uye.rocks', 'uyecat-server'])
        self.assertEqual(server['UYECAT_API_SPOTIFY_REDIRECT_URI'], 'https://cat.uye.rocks/spotify/callback')
        self.assertEqual(shared['UYECAT_NOTIFY_WEB_URL'], 'https://cat.uye.rocks')
        for name in ('ISSUER', 'INTERNAL_URL'):
            self.assertEqual(server[f'UYECAT_KEYCLOAK_{name}'], gate[f'APP_KEYCLOAK__{name}'])
        # The whole site or nothing, no second factor and the default body limit.
        site = VARS['uye_deploy_uye_gate_uyecat_env']
        self.assertEqual({name.removeprefix('APP_SITES__UYECAT__'): value for name, value in site.items()}, {
            'HOST': 'cat.uye.rocks', 'UPSTREAM': 'http://uyecat-server:8040', 'CLIENT_ID': 'uyecat',
            'CLIENT_SECRET': '{{ uye_deploy_uye_gate_uyecat_secret }}'})
        self.assertFalse(set(VARS['uye_deploy_uyecat_operator_keys']) & set(shared) | set(VARS['uye_deploy_uyecat_operator_keys']) & set(server))
        for task in yaml.safe_load((ROLE / 'tasks/uyecat.yml').read_text()):
            if re.search(r'_password\b|slurp|managed_env|uyecat_app_env', json.dumps(task)):
                self.assertIs(task.get('no_log'), True, task['name'])
        required = task_named('tasks/uyecat.yml', 'Require uyecat dependencies')['ansible.builtin.assert']['that']
        for group in ('postgres', 'keycloak', 'telemetry', 'lexikon', 'uye_gate', 'observability', 'tg_alerter'):
            self.assertIn(f'uye_deploy_{group}_enabled | bool', required)
        self.assertIs(DEFAULTS['uye_deploy_uyecat_enabled'], False)
        self.assertIn('https://github.com/{{ uye_deploy_uyecat_github_repo }}/.github/workflows/deploy.yml@refs/heads/main',
                      (ROOT / 'playbooks/uyecat.yml').read_text())
        self.assertIn('cat.uye.rocks', yaml.safe_load((ROOT / 'roles/edge/defaults/main.yml').read_text())['edge_cert_domains'])

    def test_tg_alerter_gets_the_secret_of_the_messages_only_with_uyecat(self):
        task = task_named('tasks/tg-alerter.yml', 'Set or remove the secret of the services that send messages')
        self.assertEqual(task['ansible.builtin.lineinfile']['state'],
                         "{{ (uye_deploy_uyecat_enabled | bool) | ternary('present', 'absent') }}")
        self.assertIs(task['no_log'], True)
        self.assertIn('TG_ALERTER_MESSAGES_SECRET=', task['ansible.builtin.lineinfile']['line'])
        seed = task_named('tasks/tg-alerter.yml', 'Seed the secret of the services that send messages once')
        self.assertEqual(seed['vars']['uye_deploy_secret_file'], '{{ uye_deploy_uyecat_notify_secret_path }}')
        # Another file than the webhook secret: a sender of messages must not fake alerts.
        self.assertNotEqual(VARS['uye_deploy_uyecat_notify_secret_path'], VARS['uye_deploy_tg_alerter_webhook_secret_path'])
        names = [item['name'] for item in yaml.safe_load((ROLE / 'tasks/main.yml').read_text())]
        self.assertLess(names.index('Install tg-alerter environment when enabled'), names.index('Install uyecat inputs when enabled'))

    def test_uyecat_group_releases_the_server_image_twice_in_order(self):
        images = VARS['uye_deploy_group_uyecat']['images']
        self.assertEqual([(i['key'], i['repo'], i['service']) for i in images], [
            ('server', 'ghcr.io/uye-ltd/uyecat-server', 'uyecat-server'),
            ('worker', 'ghcr.io/uye-ltd/uyecat-server', 'uyecat-worker'),
            ('client', 'ghcr.io/uye-ltd/uyecat-client', 'uyecat-client')])

    def test_uyeradio_and_uyecast_reach_the_broker_with_their_own_users(self):
        for name in ('uyecast', 'uyeradio'):
            env = VARS[f'uye_deploy_{name}_managed_env']
            self.assertEqual(env[f'{name.upper()}_BROKER__URL'],
                             f'amqp://{name}:{{{{ uye_deploy_{name}_broker_password }}}}@rabbitmq:5672/')
        self.assertIn('uye_deploy_rabbitmq_enabled | bool',
                      task_named('tasks/uyeradio.yml', 'Require uyeradio dependencies')['ansible.builtin.assert']['that'])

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

    def test_uyepress_server_is_unpublished_and_client_publishes_loopback_only(self):
        internal = {r['name']: r.get('internal') for r in yaml.safe_load((ROLE / 'vars/main.yml').read_text())
                    ['uye_deploy_networks']}
        server_cfg = compose_config('uyepress', self.manifest('uyepress-server.yml'))
        server = server_cfg['services']['uyepress-server']
        self.assertNotIn('ports', server)
        self.assertEqual(server['env_file'][0]['path'] if isinstance(server['env_file'][0], dict)
                         else server['env_file'][0], '/etc/uye-deploy/secrets/uyepress.env')
        self.assertTrue(server['read_only'])
        self.assertEqual(server['cap_drop'], ['ALL'])
        server_nets = {server_cfg['networks'][n]['name'] for n in server['networks']}
        self.assertEqual(server_nets, {'uyepress-net', 'postgres-net', 'uyepress-egress'})
        client_cfg = compose_config('uyepress', COMPOSE / 'uyepress-client.yml')
        client = client_cfg['services']['uyepress-client']
        self.assertEqual([(p['host_ip'], p['published'], p['target']) for p in client['ports']],
                         [('127.0.0.1', '8012', 80)])
        self.assertEqual(client['environment']['API_UPSTREAM'], 'http://uyepress-server:8010')
        self.assertNotIn('APP_API_BASE_URL', client['environment'])
        client_nets = {client_cfg['networks'][n]['name'] for n in client['networks']}
        self.assertEqual(client_nets, {'uyepress-net', 'uyepress-public'})
        # Shared link has no egress; each container has exactly one non-internal network,
        # and the server never shares the network that carries the published port.
        self.assertTrue(internal['uyepress-net'])
        self.assertEqual([n for n in server_nets if not internal[n] and n != 'postgres-net'], ['uyepress-egress'])
        self.assertEqual([n for n in client_nets if not internal[n]], ['uyepress-public'])
        self.assertFalse(server_nets & {'uyepress-public'})

    def test_uyepress_server_without_the_keycloak_login_is_not_recreated(self):
        """The text the server had before the login existed; any other text restarts the container."""
        self.assertEqual(hashlib.sha256(render_uyepress(login=False).encode()).hexdigest(),
                         '2b27b9f39aa3abee6082946f33023470abd8a0da8b6f2ee1c30e81835f63cb0c')

    def test_uyepress_server_with_the_keycloak_login_only_joins_two_internal_networks(self):
        catalog = {r['name']: r for r in VARS['uye_deploy_networks']}
        path = self.rendered / 'uyepress-server.yml'
        path.write_text(render_uyepress(login=True))
        config = compose_config('uyepress', path)
        plain = compose_config('uyepress', self.manifest('uyepress-server.yml'))
        added = {config['networks'][n]['name'] for n in set(config['networks']) - set(plain['networks'])}
        self.assertEqual(added, {'auth-net', 'gate-net'})
        self.assertTrue(all(catalog[name]['internal'] for name in added))
        service, before = config['services']['uyepress-server'], plain['services']['uyepress-server']
        self.assertEqual(set(service.pop('networks')) - set(before.pop('networks')), {'auth', 'gate'})
        self.assertEqual(service, before)
        # The groups that own the networks, and the gate itself.
        required = task_named('tasks/uyepress.yml', 'Require what the Keycloak login of uyepress needs')
        self.assertEqual(required['when'], 'uye_deploy_uyepress_keycloak_login | bool')
        self.assertEqual({catalog[name]['owner'] for name in added}, {'infra-keycloak', 'lexikon'})
        self.assertEqual(set(required['ansible.builtin.assert']['that']),
                         {f'uye_deploy_{group}_enabled | bool' for group in ('keycloak', 'uye_gate', 'lexikon')})

    def test_uyepress_server_reaches_trawl_with_and_without_the_keycloak_login(self):
        for login in (False, True):
            with self.subTest(login=login):
                configs = []
                for trawl in (False, True):
                    path = self.rendered / 'uyepress-server.yml'
                    path.write_text(render_uyepress(login, trawl))
                    configs.append(compose_config('uyepress', path))
                plain, config = configs
                added = {config['networks'][n]['name'] for n in set(config['networks']) - set(plain['networks'])}
                self.assertEqual(added, {'trawl-net'})
                service, before = config['services']['uyepress-server'], plain['services']['uyepress-server']
                self.assertEqual(set(service.pop('networks')) - set(before.pop('networks')), {'trawl'})
                settings = service.pop('environment')
                self.assertEqual(settings, {'UYEPRESS_UYEDIG__TRAWL_URL': 'http://trawl:8191/scrape',
                                            'UYEPRESS_UYEDIG__ADAPTER_TIMEOUT': '120'})
                self.assertLessEqual(set(settings), set(VARS['uye_deploy_uyepress_reserved_keys']))
                before.pop('environment', None)
                self.assertEqual(service, before)

    def test_trawl_is_confined_and_unpublished(self):
        config = compose_config('infra-trawl', self.manifest('trawl.yml'))
        service = config['services']['trawl']
        self.assertNotIn('ports', service)
        self.assertNotIn('volumes', service)
        self.assertTrue(service['read_only'])
        self.assertEqual(service['cap_drop'], ['ALL'])
        self.assertEqual(service['security_opt'], ['no-new-privileges:true'])
        for limit in ('mem_limit', 'cpus', 'pids_limit'):
            self.assertIn(limit, service)
        self.assertEqual((service['expose'], service['labels']),
                         (['8191'], {'uye.telemetry.scrape': 'true', 'uye.telemetry.port': '8191'}))
        # Consumers share only an internal network with it.
        internal = {r['name']: r['internal'] for r in VARS['uye_deploy_networks']}
        networks = {config['networks'][n]['name'] for n in service['networks']}
        self.assertEqual(networks, {'trawl-net', 'trawl-egress', 'proxy-net', 'telemetry-net'})
        self.assertEqual([n for n in networks if not internal[n]], ['trawl-egress'])

    def test_trawl_proxy_entries_differ_and_name_the_gateway(self):
        """TRAWL sets a refused entry aside for all sites, so equal entries would leave no fallback."""
        service = compose_config('infra-trawl', self.manifest('trawl.yml'))['services']['trawl']
        entries = service['environment']['RESIDENTIAL_PROXY_URL'].split(',')
        self.assertEqual(entries, [f'http://t{n}:x@proxy-service:3128' for n in range(1, 9)])

    def test_the_keycloak_login_of_uyepress_is_off_by_default(self):
        self.assertIs(DEFAULTS['uye_deploy_uyepress_keycloak_login'], False)

    def test_uye_gate_gets_the_whole_site_uyepress_or_nothing(self):
        """An incomplete site stops the gate, and Lexikon with it."""
        site = VARS['uye_deploy_uye_gate_uyepress_env']
        self.assertEqual({name.removeprefix('APP_SITES__UYEPRESS__'): value for name, value in site.items()}, {
            'HOST': 'press.uye.rocks', 'UPSTREAM': 'http://uyepress-server:8010', 'CLIENT_ID': 'uyepress',
            'CLIENT_SECRET': '{{ uye_deploy_uye_gate_uyepress_secret }}', 'ACR_VALUES': '2',
            'MAX_BODY_BYTES': str(30 * 1024 ** 2)})
        self.assertFalse([name for name in VARS['uye_deploy_uye_gate_managed_env'] if 'UYEPRESS' in name])
        server = compose_config('uyepress', self.manifest('uyepress-server.yml'))['services']['uyepress-server']
        self.assertIn(':8010/', json.dumps(server['healthcheck']))
        # The realm is that of the gate.
        backend, gate = VARS['uye_deploy_uyepress_keycloak_env'], VARS['uye_deploy_uye_gate_managed_env']
        self.assertEqual(backend, {f'UYEPRESS_KEYCLOAK__{name}': gate[f'APP_KEYCLOAK__{name}'] for name in ('ISSUER', 'INTERNAL_URL')})
        self.assertLessEqual(set(backend), set(VARS['uye_deploy_uyepress_reserved_keys']))
        env = jinja2.Environment(undefined=jinja2.StrictUndefined, trim_blocks=True)
        for path, name, variable in (('tasks/uye-gate.yml', 'Set or remove the site uyepress', 'uye_deploy_uye_gate_uyepress_env'),
                                     ('tasks/uyepress.yml', 'Set or remove the Keycloak settings of uyepress', 'uye_deploy_uyepress_keycloak_env')):
            with self.subTest(path):
                task = task_named(path, name)
                self.assertTrue(task['no_log'])
                block = task['ansible.builtin.blockinfile']
                self.assertEqual(env.from_string(block['block']).render({variable: {'A': '1', 'B': 'x y'}}), "A='1'\nB='x y'\n")
                self.assertEqual((block['state'], block['mode']),
                                 ("{{ (uye_deploy_uyepress_keycloak_login | bool) | ternary('present', 'absent') }}", '0600'))

    def test_uye_gate_is_not_changed_without_the_secret_of_uyepress(self):
        facts = task_named('tasks/uye-gate.yml', 'Check that every uye-gate secret is present')['ansible.builtin.set_fact']
        env = jinja2.Environment()
        env.filters['bool'] = bool
        complete = env.compile_expression(facts['uye_deploy_uye_gate_complete'].strip()[2:-2])
        base = {f'uye_deploy_uye_gate_{name}': 'a' * 64 for name in ('owner_password', 'app_password', 'lexikon_secret')}
        off = {'uye_deploy_uyepress_keycloak_login': False, 'uye_deploy_uye_gate_uyepress_secret': '',
               'uye_deploy_uyeradio_enabled': False, 'uye_deploy_uye_gate_uyeradio_secret': '',
               'uye_deploy_uyecast_enabled': False, 'uye_deploy_uye_gate_uyecast_secret': '',
               'uye_deploy_uyecat_enabled': False, 'uye_deploy_uye_gate_uyecat_secret': ''}
        for flag, name in (('uyepress_keycloak_login', 'uyepress'), ('uyeradio_enabled', 'uyeradio'),
                           ('uyecast_enabled', 'uyecast'), ('uyecat_enabled', 'uyecat')):
            for enabled, secret, expected in ((False, '', True), (True, '', False), (True, 'b' * 64, True)):
                with self.subTest((name, enabled, secret)):
                    self.assertIs(complete(**{**base, **off, f'uye_deploy_{flag}': enabled,
                                              f'uye_deploy_uye_gate_{name}_secret': secret}), expected)
        names = [task['name'] for task in yaml.safe_load((ROLE / 'tasks/uye-gate.yml').read_text())]
        self.assertLess(names.index('Require the uye-gate Postgres tenant and the client secrets'), names.index('Set or remove the site uyepress'))
        self.assertLess(names.index('Set or remove the site uyepress'), names.index('Set or remove the site uyeradio'))

    def test_one_run_installs_the_hook_then_the_secret_then_the_server_then_the_gate(self):
        """An older hook refuses the new secret, and the gate needs the secret and should find its backend."""
        names = [task['name'] for task in yaml.safe_load((ROLE / 'tasks/main.yml').read_text())]
        steps = ['Install executor code and root-owned helpers', 'Create or verify declared Docker volumes and networks',
                 'Install Keycloak secrets when enabled', 'Install uyepress server environment when enabled',
                 'Install uyeradio inputs when enabled', 'Install uyecast inputs when enabled',
                 'Install uyecat inputs when enabled',
                 'Install uye-gate environment when enabled', 'Validate installed Compose manifests']
        self.assertEqual(sorted(steps, key=names.index), steps)
        recreated = [task for task in yaml.safe_load((ROLE / 'tasks/uyepress.yml').read_text())
                     if task.get('ansible.builtin.include_tasks') == 'recreate.yml']
        self.assertEqual(len(recreated), 1)

    def test_uyeradio_containers_are_confined(self):
        limits = {'icecast': 256, 'server': 512, 'liquidsoap': 1024, 'client': 128}
        declared = {r['name']: r for r in VARS['uye_deploy_networks']}
        networks = {}
        for name, limit in limits.items():
            with self.subTest(name):
                config = compose_config('uyeradio', self.manifest(f'uyeradio-{name}.yml'))
                service = config['services'][f'uyeradio-{name}']
                self.assertTrue(service['read_only'])
                self.assertEqual(service['cap_drop'], ['ALL'])
                self.assertEqual(service['security_opt'], ['no-new-privileges:true'])
                self.assertEqual((int(service['mem_limit']), service['pids_limit']), (limit * 1024 ** 2, 200))
                self.assertNotIn('healthcheck', service)  # the images have it
                self.assertEqual([(p['host_ip'], p['published'], p['target']) for p in service.get('ports', [])],
                                 [('127.0.0.1', '8022', 80)] if name == 'client' else [])
                networks[name] = {config['networks'][n]['name'] for n in service['networks']}
        self.assertEqual(networks, {
            'icecast': {'uyeradio-net'}, 'liquidsoap': {'uyeradio-net'},
            'client': {'uyeradio-net', 'uyeradio-public'},
            'server': {'uyeradio-net', 'postgres-net', 'auth-net', 'gate-net', 'telemetry-net', 'rabbitmq-net'}})
        self.assertTrue(declared['uyeradio-net']['internal'])
        self.assertFalse(declared['uyeradio-public']['internal'])
        # The owners of the networks that uyeradio does not create.
        required = task_named('tasks/uyeradio.yml', 'Require uyeradio dependencies')['ansible.builtin.assert']['that']
        for group in ('postgres', 'keycloak', 'telemetry', 'lexikon', 'uye_gate', 'rabbitmq'):
            self.assertIn(f'uye_deploy_{group}_enabled | bool', required)

    def test_uyeradio_containers_get_only_their_own_secrets(self):
        files = {name: compose_config('uyeradio', self.manifest(f'uyeradio-{name}.yml'))['services'][f'uyeradio-{name}']
                 .get('env_file', []) for name in ('icecast', 'server', 'liquidsoap', 'client')}
        self.assertEqual({name: [f['path'] for f in value] for name, value in files.items()},
                         {**{name: [path] for name, path in VARS['uye_deploy_uyeradio_env_paths'].items()}, 'client': []})
        seeded = task_named('tasks/uyeradio.yml', 'Seed the uyeradio secrets once')['loop']
        self.assertEqual([item['names'] for item in seeded], [
            ['UYERADIO_STREAM_SECRET'], ['UYERADIO_ICECAST_SOURCE_PASSWORD', 'UYERADIO_ICECAST_ADMIN_PASSWORD']])
        copied = task_named('tasks/uyeradio.yml', 'Write the secrets of liquidsoap')['ansible.builtin.copy']['content']
        self.assertEqual(re.findall(r'(?m)^(\w+)=', copied), ['UYERADIO_ICECAST_SOURCE_PASSWORD', 'UYERADIO_STREAM_SECRET'])
        # A managed value would replace the seeded one.
        self.assertNotIn('UYERADIO_STREAM_SECRET', VARS['uye_deploy_uyeradio_managed_env'])
        for task in yaml.safe_load((ROLE / 'tasks/uyeradio.yml').read_text()):
            if re.search(r'_password\b|_secret\b|slurp|managed_env', json.dumps(task)):
                self.assertIs(task.get('no_log'), True, task['name'])

    def test_uyeradio_addresses_agree(self):
        def service(name):
            return compose_config('uyeradio', self.manifest(f'uyeradio-{name}.yml'))['services'][f'uyeradio-{name}']

        api, icecast = 'http://uyeradio-server:8020', 'http://uyeradio-icecast:8000'
        self.assertEqual(service('client')['environment'], {'API_UPSTREAM': api, 'ICECAST_UPSTREAM': icecast})
        self.assertEqual(service('liquidsoap')['environment'], {
            'UYERADIO_ICECAST_HOST': 'uyeradio-icecast', 'UYERADIO_TRACK_WEBHOOK_URL': f'{api}/internal/tracks'})
        server, env = service('server'), VARS['uye_deploy_uyeradio_managed_env']
        self.assertEqual(server['expose'], ['8020'])
        self.assertEqual({k: v for k, v in server['labels'].items() if k.startswith('uye.telemetry.')}, {
            'uye.telemetry.scrape': 'true', 'uye.telemetry.port': '8020', 'uye.telemetry.job': 'uyeradio'})
        self.assertEqual(env['UYERADIO_ICECAST_STATUS_URL'], f'{icecast}/status-json.xsl')
        self.assertEqual(json.loads(env['UYERADIO_ALLOWED_HOSTS']), ['radio.uye.rocks', 'uyeradio-server'])
        gate, site = VARS['uye_deploy_uye_gate_managed_env'], VARS['uye_deploy_uye_gate_uyeradio_env']
        for name in ('ISSUER', 'INTERNAL_URL'):
            self.assertEqual(env[f'UYERADIO_KEYCLOAK__{name}'], gate[f'APP_KEYCLOAK__{name}'])
        # An incomplete site stops the gate for every site.
        self.assertEqual({name.removeprefix('APP_SITES__UYERADIO__'): value for name, value in site.items()}, {
            'HOST': 'radio.uye.rocks', 'UPSTREAM': api, 'CLIENT_ID': 'uyeradio',
            'CLIENT_SECRET': '{{ uye_deploy_uye_gate_uyeradio_secret }}', 'MAX_BODY_BYTES': str(8 * 1024 ** 2)})
        task = task_named('tasks/uye-gate.yml', 'Set or remove the site uyeradio')
        block = task['ansible.builtin.blockinfile']
        rendered = jinja2.Environment(undefined=jinja2.StrictUndefined, trim_blocks=True).from_string(
            block['block']).render(uye_deploy_uye_gate_uyeradio_env={'A': '1', 'B': 'x y'})
        self.assertEqual((rendered, task['no_log'], block['mode']), ("A='1'\nB='x y'\n", True, '0600'))
        self.assertEqual(block['state'], "{{ (uye_deploy_uyeradio_enabled | bool) | ternary('present', 'absent') }}")

    def test_uyeradio_works_without_music_and_mounts_it_read_only_and_alike(self):
        self.assertEqual((DEFAULTS['uye_deploy_uyeradio_music_paths'], DEFAULTS['uye_deploy_uyeradio_playlist_rules']), ([], {}))
        config_dir = VARS['uye_deploy_uyeradio_config_dir']
        self.assertIn(f'{config_dir}/rules/'.replace(config_dir, '/etc/uyeradio'),
                      VARS['uye_deploy_uyeradio_managed_env']['UYERADIO_PLAYLIST_RULES_FILE'])
        for music in ([], ['/srv/one', '/srv/deep/two']):
            seen = []
            for name, playlists_read_only in (('server', False), ('liquidsoap', True)):
                with self.subTest((name, music)):
                    path = self.rendered / f'{name}.yml'
                    path.write_text(render_uyeradio(name, music))
                    mounts = {m['target']: m for m in compose_config('uyeradio', path)['services'][f'uyeradio-{name}']['volumes']}
                    self.assertEqual(mounts['/playlists'].get('read_only', False), playlists_read_only)
                    self.assertEqual(mounts['/etc/uyeradio']['source'], config_dir)
                    self.assertTrue(all(m['read_only'] and not m['bind']['create_host_path']
                                        for m in mounts.values() if m['type'] == 'bind'))
                    seen.append({t: m['source'] for t, m in mounts.items() if t.startswith('/music')})
            self.assertEqual(seen, [{f'/music/{os.path.basename(p)}': p for p in music}] * 2)

    def test_a_changed_channel_list_recreates_its_readers(self):
        for name in ('server', 'liquidsoap'):
            self.assertEqual(render_uyeradio(name), render_uyeradio(name))
            self.assertNotEqual(render_uyeradio(name), render_uyeradio(name, channels='{"channels": []}\n'))

    def test_the_channel_list_has_no_copy_here(self):
        tasks = yaml.safe_load((ROLE / 'tasks/uyeradio.yml').read_text())
        git = [t for t in tasks if t.get('ansible.builtin.command', {}).get('argv', [''])[0] == 'git']
        self.assertEqual(git[1]['ansible.builtin.command']['argv'][-1], 'origin/main:channels/channels.json')
        for task in git:
            self.assertEqual((task['delegate_to'], task['become'], task['check_mode']), ('localhost', False, False))
        self.assertEqual([p for p in ROLE.rglob('channels*.json')], [])

    def test_uyeradio_has_a_certificate(self):
        self.assertIn('radio.uye.rocks', yaml.safe_load((ROOT / 'roles/edge/defaults/main.yml').read_text())['edge_cert_domains'])

    def test_proxy_service_is_loopback_only_and_consumers_have_no_egress(self):
        catalog = yaml.safe_load((ROLE / 'vars/main.yml').read_text())
        internal = {r['name']: r.get('internal') for r in catalog['uye_deploy_networks']}
        config = compose_config('proxy-service', COMPOSE / 'proxy-service.yml')
        service = config['services']['proxy-service']
        self.assertEqual([(p['host_ip'], p['published'], p['target']) for p in service['ports']],
                         [('127.0.0.1', '8013', 8000)])
        self.assertTrue(service['read_only'])
        self.assertEqual(service['cap_drop'], ['ALL'])
        self.assertNotIn('environment', service)
        networks = {config['networks'][n]['name'] for n in service['networks']}
        self.assertEqual(networks, {'proxy-net', 'proxy-egress', 'postgres-net'})
        self.assertTrue(internal['proxy-net'])
        self.assertFalse(internal['proxy-egress'])
        # The encryption key is seeded once; a managed value would overwrite it.
        self.assertNotIn('APP_ENCRYPTION_KEY', catalog['uye_deploy_proxy_service_managed_env'])

    def test_keycloak_follows_its_runtime_contract(self):
        internal = {r['name']: r.get('internal') for r in yaml.safe_load((ROLE / 'vars/main.yml').read_text())
                    ['uye_deploy_networks']}
        config = compose_config('infra-keycloak', COMPOSE / 'keycloak.yml')
        service = config['services']['keycloak']
        self.assertEqual([(p['host_ip'], p['published'], p['target']) for p in service['ports']],
                         [('127.0.0.1', '8016', 8080)])
        self.assertTrue(service['read_only'])
        self.assertEqual(service['cap_drop'], ['ALL'])
        self.assertEqual(service['security_opt'], ['no-new-privileges:true'])
        self.assertEqual(int(service['mem_limit']), 2 * 1024 ** 3)
        self.assertEqual(service['tmpfs'], ['/tmp:size=128m,mode=1777',
                                            '/opt/keycloak/data:size=64m,uid=1000,gid=0,mode=0700'])
        self.assertNotIn('healthcheck', service)  # the image has it
        environment = service['environment']
        self.assertEqual(environment['KC_DB_URL'], 'jdbc:postgresql://postgres:5432/keycloak')
        self.assertEqual(environment['KC_DB_USERNAME'], 'keycloak_owner')
        self.assertFalse([name for name in environment if name.endswith(('PASSWORD', 'SECRET'))])
        networks = {config['networks'][n]['name'] for n in service['networks']}
        self.assertEqual(networks, {'auth-net', 'postgres-net', 'keycloak-egress', 'telemetry-net', 'mail-net'})
        self.assertTrue(internal['auth-net'])
        self.assertFalse(internal['keycloak-egress'])
        self.assertEqual(service['labels']['uye.telemetry.port'], '9000')
        self.assertIn('9000', service['expose'])

    def test_uye_gate_follows_its_runtime_contract(self):
        catalog = yaml.safe_load((ROLE / 'vars/main.yml').read_text())
        internal = {r['name']: r.get('internal') for r in catalog['uye_deploy_networks']}
        config = compose_config('uye-gate', COMPOSE / 'uye-gate.yml')
        service = config['services']['uye-gate']
        self.assertEqual([(p['host_ip'], p['published'], p['target']) for p in service['ports']],
                         [('127.0.0.1', '8017', 8000)])
        self.assertTrue(service['read_only'])
        self.assertEqual(service['cap_drop'], ['ALL'])
        self.assertEqual(service['security_opt'], ['no-new-privileges:true'])
        self.assertNotIn('healthcheck', service)  # the image has it
        self.assertNotIn('environment', service)  # everything comes from the root-owned file
        # Keycloak calls http://uye-gate:8000: Compose gives the service name as alias on every network.
        networks = {config['networks'][n]['name'] for n in service['networks']}
        self.assertEqual(networks, {'auth-net', 'gate-net', 'postgres-net', 'telemetry-net', 'uye-gate-public'})
        self.assertTrue(internal['auth-net'] and internal['gate-net'])
        self.assertFalse(internal['uye-gate-public'])
        self.assertIn(service['labels']['uye.telemetry.port'], service['expose'])
        # The encryption key is seeded once; a managed value would overwrite it.
        self.assertNotIn('APP_ENCRYPTION_KEY', catalog['uye_deploy_uye_gate_managed_env'])

    def test_uye_gate_and_the_lexikon_backend_find_each_other(self):
        catalog = yaml.safe_load((ROLE / 'vars/main.yml').read_text())
        config = compose_config('lexikon', COMPOSE / 'lexikon-backend.yml')
        networks = {config['networks'][name]['name']: value or {}
                    for name, value in config['services']['backend']['networks'].items()}
        self.assertEqual(set(networks), {'postgres-net', 'proxy-net', 'auth-net', 'gate-net'})
        self.assertEqual(networks['gate-net'].get('aliases'), ['lexikon-api'])
        env = catalog['uye_deploy_uye_gate_managed_env']
        self.assertEqual(env['APP_SITES__LEXIKON__UPSTREAM'], 'http://lexikon-api:8000')
        # Both verify the same realm, and one secret feeds the gate and Keycloak.
        tasks = yaml.safe_load((ROLE / 'tasks/lexikon.yml').read_text())
        backend = next(task['vars']['uye_deploy_lexikon_keycloak_env'] for task in tasks
                       if 'uye_deploy_lexikon_keycloak_env' in task.get('vars', {}))
        self.assertEqual(set(backend), {'APP_KEYCLOAK__ISSUER', 'APP_KEYCLOAK__INTERNAL_URL'})
        for name, value in backend.items():
            self.assertEqual(env[name], value)
        self.assertIn('uye_deploy_uye_gate_lexikon_secret', env['APP_SITES__LEXIKON__CLIENT_SECRET'])

    def test_lexikon_networks_exist_wherever_its_manifest_is_installed(self):
        owners = {r['name']: r['owner'] for r in
                  yaml.safe_load((ROLE / 'vars/main.yml').read_text())['uye_deploy_networks']}
        required = yaml.safe_load((ROLE / 'tasks/lexikon.yml').read_text())[0]['ansible.builtin.assert']['that']
        for group in ('postgres', 'proxy_service', 'keycloak'):
            self.assertIn(f'uye_deploy_{group}_enabled | bool', required)
        for network in compose_config('lexikon', COMPOSE / 'lexikon-backend.yml')['networks'].values():
            self.assertIn(owners[network['name']], {'lexikon', 'infra-postgres', 'proxy-service', 'infra-keycloak'})

    def test_uye_mail_follows_its_runtime_contract(self):
        catalog = yaml.safe_load((ROLE / 'vars/main.yml').read_text())
        declared = {r['name']: r for r in catalog['uye_deploy_networks']}
        config = compose_config('uye-mail', COMPOSE / 'uye-mail.yml')
        service = config['services']['uye-mail']
        self.assertNotIn('ports', service)
        self.assertNotIn('healthcheck', service)  # the image has it
        self.assertTrue(service['read_only'])
        self.assertEqual(service['cap_drop'], ['ALL'])
        self.assertEqual(service['security_opt'], ['no-new-privileges:true'])
        self.assertEqual({config['networks'][n]['name'] for n in service['networks']},
                         {'mail-net', 'mail-egress', 'telemetry-net'})
        # The relay trusts this subnet, so it must be the one of mail-net, which has no way out.
        self.assertEqual(service['environment'], {'RELAY_SUBNET': declared['mail-net']['subnet']})
        self.assertTrue(declared['mail-net']['internal'])
        self.assertFalse(declared['mail-egress']['internal'])
        mount = next(m for m in service['volumes'] if m['type'] == 'bind')
        self.assertFalse(mount['bind']['create_host_path'])
        self.assertEqual(mount['source'], str(Path(catalog['uye_deploy_uye_mail_credentials_path']).parent))

    def test_uye_mail_server_follows_its_runtime_contract(self):
        declared = {r['name']: r for r in VARS['uye_deploy_networks']}
        config = compose_config('uye-mail-server', COMPOSE / 'uye-mail-server.yml')
        service = config['services']['uye-mail-server']
        self.assertNotIn('healthcheck', service)  # the image has it
        self.assertEqual(service['cap_drop'], ['ALL'])
        self.assertEqual(service['security_opt'], ['no-new-privileges:true'])
        self.assertEqual(service['stop_grace_period'], '1m0s')
        # Only port 25 is public, and for IPv4 only. The other two have no TLS.
        self.assertEqual({(p['host_ip'], p['published'], p['target']) for p in service['ports']},
                         {('0.0.0.0', '25', 25), ('127.0.0.1', '10465', 10465), ('127.0.0.1', '10993', 10993)})
        networks = {config['networks'][n]['name'] for n in service['networks']}
        self.assertEqual(networks, {'mail-inbound', 'mail-net', 'telemetry-net'})
        # Docker takes the default route and the published ports from the only network with a way out.
        self.assertEqual([name for name in networks if not declared[name]['internal']], ['mail-inbound'])
        self.assertEqual(service['environment']['INBOUND_SUBNET'], declared['mail-inbound']['subnet'])
        self.assertIn(service['environment']['CATCH_ALL'], ('on', 'off'))
        self.assertIn(service['labels']['uye.telemetry.port'], service['expose'])
        mounts = {m['target']: m for m in service['volumes']}
        self.assertEqual(set(mounts), {'/var/mail', '/var/mail-state', '/run/uye-mail'})
        self.assertFalse(mounts['/run/uye-mail']['bind']['create_host_path'])
        self.assertEqual(mounts['/run/uye-mail']['source'], str(Path(VARS['uye_deploy_uye_mail_server_password_path']).parent))

    def test_only_uye_mail_server_is_on_mail_inbound_and_the_relay_keeps_its_name(self):
        for filename in EXPECTED:
            text = self.manifest(filename).read_text()
            self.assertEqual('name: mail-inbound\n' in text, filename == 'uye-mail-server.yml', filename)
            # On mail-net a service answers to its name and its aliases.
            for aliases in re.findall(r'aliases:.*', text):
                self.assertNotRegex(aliases, r'\buye-mail\b', filename)
        self.assertEqual([f for f, (service, _) in EXPECTED.items() if service == 'uye-mail'], ['uye-mail.yml'])

    def test_mail_net_exists_wherever_the_keycloak_manifest_is_installed(self):
        """Keycloak could not be recreated if its manifest named a network that nobody created."""
        catalog = yaml.safe_load((ROLE / 'vars/main.yml').read_text())
        owners = {r['name']: r['owner'] for r in catalog['uye_deploy_networks']}
        always = {'infra-keycloak', 'infra-postgres', 'infra-telemetry'}  # required by tasks/keycloak.yml
        config = compose_config('infra-keycloak', COMPOSE / 'keycloak.yml')
        for network in config['networks'].values():
            self.assertIn(owners[network['name']], always, network['name'])

    def test_only_images_with_a_service_get_a_manifest(self):
        tasks = {task['name']: task for task in yaml.safe_load((ROLE / 'tasks/main.yml').read_text())}
        env = jinja2.Environment()
        env.filters['flatten'] = lambda value: [item for part in value for item in part]
        group = yaml.safe_load((ROLE / 'vars/main.yml').read_text())['uye_deploy_group_keycloak']
        for name in ('Install trusted static Compose manifests', 'Validate installed Compose manifests'):
            with self.subTest(name):
                loop = tasks[name]['loop'].strip()[2:-2]
                items = env.compile_expression(loop)(uye_deploy_active_groups=[group])
                self.assertEqual([item['key'] for item in items], ['keycloak'])

    def test_personal_ports_are_loopback_and_shm_preserves_its_project_network(self):
        for manifest, service_name, project, published, target in (
            ('lexikon-backend.yml', 'backend', 'lexikon', '8014', 8000),
            ('lexikon-web.yml', 'web', 'lexikon', '8015', 8080),
            ('shm-web.yml', 'web', 'shm', '8088', 80),
        ):
            with self.subTest(manifest=manifest):
                config = compose_config(project, self.manifest(manifest))
                service = config['services'][service_name]
                self.assertEqual([(p['host_ip'], p['published'], p['target']) for p in service['ports']],
                                 [('127.0.0.1', published, target)])
        api = compose_config('shm', self.manifest('shm-api.yml'))
        self.assertEqual(api['networks']['default']['name'], 'shm_default')
        self.assertEqual(api['services']['api']['environment']['MQTT_HOST'], 'mosquitto')
        self.assertTrue(all(not mount['bind']['create_host_path']
                            for mount in api['services']['api']['volumes']))

    def test_navidrome_is_loopback_only_and_matches_the_catalog_paths(self):
        catalog = yaml.safe_load((ROLE / 'vars/main.yml').read_text())
        for manifest, service_name, published, target in (
            ('navidrome.yml', 'navidrome', '4533', 4533), ('navidrome-static.yml', 'static', '4534', 80)):
            with self.subTest(manifest=manifest):
                service = compose_config('navidrome-hub', self.manifest(manifest))['services'][service_name]
                self.assertEqual([(p['host_ip'], p['published'], p['target']) for p in service['ports']],
                                 [('127.0.0.1', published, target)])
        service = compose_config('navidrome-hub', self.manifest('navidrome.yml'))['services']['navidrome']
        # Root would leave files in the data directory that a later non-root start cannot write.
        self.assertEqual(service['user'], '1000:1000')
        self.assertTrue(service['read_only'])
        self.assertEqual(service['cap_drop'], ['ALL'])
        # A typo in a path must fail, not start Navidrome with an empty database.
        self.assertTrue(all(not mount['bind']['create_host_path'] for mount in service['volumes']))
        sources = {mount['target']: mount['source'] for mount in service['volumes']}
        self.assertEqual(sources['/data'], catalog['uye_deploy_navidrome_home'] + '/data')
        self.assertEqual(sources['/backups'], catalog['uye_deploy_navidrome_backup_path'])

    def test_plex_is_loopback_only_and_can_stop_cleanly(self):
        service = compose_config('plex-hub', self.manifest('plex.yml'))['services']['plex']
        self.assertEqual([(p['host_ip'], p['published'], p['target']) for p in service['ports']],
                         [('127.0.0.1', '32400', 32400)])
        self.assertEqual(service['cap_drop'], ['ALL'])
        # Plex takes about 10 seconds to close its database; after the timeout Docker kills it.
        self.assertEqual(service['stop_grace_period'], '1m0s')
        self.assertTrue(all(not mount['bind']['create_host_path']
                            for mount in service['volumes'] if mount['type'] == 'bind'))

    def test_plex_exporter_holds_the_token_without_egress(self):
        catalog = yaml.safe_load((ROLE / 'vars/main.yml').read_text())
        internal = {r['name']: r.get('internal') for r in catalog['uye_deploy_networks']}
        config = compose_config('plex-hub', self.manifest('plex-exporter.yml'))
        service = config['services']['exporter']
        self.assertNotIn('ports', service)
        self.assertTrue(service['read_only'])
        networks = {config['networks'][n]['name'] for n in service['networks']}
        self.assertEqual(networks, {'plex-metrics-net', 'telemetry-net'})
        self.assertTrue(all(internal[name] for name in networks))
        mount = service['volumes'][0]
        token = Path(catalog['uye_deploy_plex_token_path'])
        self.assertEqual(mount['source'], str(token.parent))
        self.assertEqual(service['environment']['PLEX_TOKEN_FILE'], f"{mount['target']}/{token.name}")
        self.assertIn(service['labels']['uye.telemetry.port'], service['expose'])

    def test_uyepress_operator_env_cannot_override_managed_keys(self):
        catalog = yaml.safe_load((ROLE / 'vars/main.yml').read_text())
        reserved = set(catalog['uye_deploy_uyepress_reserved_keys'])
        self.assertLessEqual(set(catalog['uye_deploy_uyepress_managed_env']), reserved)
        self.assertLessEqual({'UYEPRESS_AUTH__SESSION_SECRET', 'UYEPRESS_AUTH__ADMIN_PASSWORD_HASH'}, reserved)


class MailCredentialsTest(unittest.TestCase):
    def test_every_task_that_handles_the_credentials_hides_them(self):
        play = yaml.safe_load((ROLE.parents[1] / 'playbooks/uye-mail.yml').read_text())[0]
        tasks = play['pre_tasks'] + yaml.safe_load((ROLE / 'tasks/uye-mail.yml').read_text())
        handling = [task for task in tasks if re.search(r'smtp_(login|key)|\.stdout|find-generic-password', json.dumps(task))]
        self.assertEqual(len(handling), 4)
        for task in handling:
            self.assertIs(task.get('no_log'), True, task['name'])

    def test_no_playbook_or_inventory_sets_the_credentials(self):
        for path in [*(ROLE.parents[1] / 'inventory').rglob('*.yml'), *(ROLE.parents[1] / 'playbooks').glob('*.yml')]:
            if path.name != 'uye-mail.yml':
                self.assertNotRegex(path.read_text(), r'uye_mail_smtp_(login|key)')


class MailServerPasswordTest(unittest.TestCase):
    PASSWORD = 'correct horse "battery"'

    def setUp(self):
        self.play = yaml.safe_load((ROOT / 'playbooks/uye-mail-server.yml').read_text())[0]
        self.hash = next(t for t in self.play['pre_tasks'] if t['name'].startswith('Hash the mailbox password'))

    def run_hash(self, stderr, salt='', rc=0):
        """Run the shell of the playbook with a Keychain that prints `stderr`, as `security -g` does."""
        with tempfile.TemporaryDirectory() as directory:
            fake = Path(directory) / 'security'
            (Path(directory) / 'answer').write_text(stderr)
            fake.write_text(f'#!/bin/sh\necho "keychain: x"\ncat "{directory}/answer" >&2\nexit {rc}\n')
            fake.chmod(0o755)
            argv = self.hash['ansible.builtin.command']['argv']
            return subprocess.run([*argv[:4], 'item', 'account', salt], capture_output=True, text=True,
                                  env={'PATH': f"{directory}:{os.environ['PATH']}"})

    def test_the_same_password_and_salt_give_the_same_hash(self):
        answer = f'password: "{self.PASSWORD}"\nkeychain: "/x"\n'
        first = self.run_hash(answer)
        self.assertRegex(first.stdout, r'^\$6\$[./0-9A-Za-z]{16}\$[./0-9A-Za-z]{86}\n$')
        salt = re.findall(next(re.findall(r"regex_findall\('(.*?)'\)", a)[0]
                               for a in self.hash['ansible.builtin.command']['argv'] if 'regex_findall' in a), first.stdout)[0]
        self.assertEqual(self.run_hash(answer, salt).stdout, first.stdout)
        self.assertNotEqual(self.run_hash(answer.replace('horse', 'mouse'), salt).stdout, first.stdout)
        # The hash that passlib makes for the same input.
        known = self.run_hash('password: "Hello world!"\n', 'saltstring')
        self.assertEqual(known.stdout.strip(), '$6$saltstring$svn8UoSVapNtMuq1ukKS4tPQd8iKwSMHWjl/O817G3uBnIFNjnQJ'
                                               'uesI68u4OTLiBFdcbYEdFCoEOfaS35inz1')

    def test_unusable_passwords_are_refused_and_never_shown(self):
        for answer, rc, expected in (
                ('password: "elevenchars"\n', 0, 4), ('password: \n', 0, 4),
                ('password: 0xD0BFD0B0D180D0BED0BBD18C  "\\320\\277\\320\\260"\n', 0, 4), ('not found\n', 44, 3)):
            with self.subTest(answer=answer):
                result = self.run_hash(answer, rc=rc)
                self.assertEqual((result.returncode, result.stdout, result.stderr), (expected, '', ''))

    def test_the_password_stays_on_the_control_machine(self):
        command = self.hash['ansible.builtin.command']
        self.assertEqual((self.hash['delegate_to'], self.hash['become'], self.hash['no_log']), ('localhost', False, True))
        self.assertIs(command['expand_argument_vars'], False)
        self.assertNotRegex(command['argv'][2], r'\{[{#%]')  # Jinja would change the script
        tasks = self.play['pre_tasks'] + yaml.safe_load((ROLE / 'tasks/uye-mail-server.yml').read_text())
        handling = [t for t in tasks if re.search(r'password_hash|\.stdout|security find|b64decode', json.dumps(t))]
        self.assertEqual(len(handling), 3)
        for task in handling:
            self.assertIs(task.get('no_log'), True, task['name'])
        for path in [*(ROOT / 'inventory').rglob('*.yml'), *(ROOT / 'playbooks').glob('*.yml')]:
            if path.name != 'uye-mail-server.yml':
                self.assertNotIn('uye_mail_server_password', path.read_text())

    def test_a_group_without_a_password_is_never_listed(self):
        names = [task['name'] for task in yaml.safe_load((ROLE / 'tasks/main.yml').read_text())]
        self.assertLess(names.index('Install the mailbox password and the mail backup when enabled'),
                        names.index('Install executor allowlist'))
        self.assertEqual(DEFAULTS['uye_deploy_uye_mail_server_password_hash'], '')
        self.assertIs(DEFAULTS['uye_deploy_uye_mail_server_enabled'], False)


class MailAccessTest(unittest.TestCase):
    HOST = yaml.safe_load((ROOT / 'inventory/host_vars/uye-home.yml').read_text())

    def test_the_mail_name_has_a_certificate_and_a_local_address(self):
        self.assertIn('mail.uye.rocks', yaml.safe_load((ROOT / 'roles/edge/defaults/main.yml').read_text())['edge_cert_domains'])
        self.assertIn('mail.uye.rocks', self.HOST['wireguard_dnsmasq_internal_names'])

    def test_mail_programs_connect_only_from_the_home_network_and_the_vpn(self):
        rules = {(rule['port'], rule.get('src')) for rule in self.HOST['ufw_rules']}
        for port in ('465', '993'):
            self.assertEqual({src for p, src in rules if p == port}, {'192.168.1.0/24', '10.0.0.0/24'})
            self.assertNotIn(self.HOST['wireguard_guest_subnet'], {src for p, src in rules if p == port})


class PostgresOffsiteTest(unittest.TestCase):
    """Settings of the offsite copies: tasks/postgres-offsite-check.yml and playbooks/postgres.yml."""
    COMPLETE = {key: value for key, value in OFFSITE.items() if key != 'uye_deploy_postgres_offsite'}
    KEY = {'uye_deploy_postgres_offsite_access_key_id': 'ci-access', 'uye_deploy_postgres_offsite_secret_access_key': 'ci/+=secret'}

    def test_settings_are_all_or_none_and_well_formed(self):
        prefix = 'uye_deploy_postgres_offsite_'
        cases = [
            ('off', {}, None),
            ('off with a leftover key', self.KEY, None),
            ('complete', {**self.COMPLETE, **self.KEY}, None),
            ('no key anywhere', self.COMPLETE, 'the server has no key'),
            ('half a key', {**self.COMPLETE, prefix + 'access_key_id': 'ci-access'}, 'must both be'),
            ('key with a space', {**self.COMPLETE, **self.KEY, prefix + 'secret_access_key': 'ci secret'}, 'must both be'),
            ('no telemetry', {**self.COMPLETE, **self.KEY, 'uye_deploy_telemetry_enabled': False}, 'telemetry group'),
        ] + [
            (f'{name}={value}', {**self.COMPLETE, **self.KEY, prefix + name: value}, 'Offsite copies need')
            for name, value in (('endpoint', ''), ('endpoint', 'http://s3.example.org'), ('endpoint', 'https://s3.example.org/x'),
                                ('bucket', ''), ('bucket', 'Ba'), ('region', 'a b'), ('prefix', '../x'), ('prefix', '${HOME}'),
                                ('age_recipient', ''), ('age_recipient', 'age1' + 'q' * 58), ('ca', 'x'))]
        with tempfile.TemporaryDirectory() as directory:
            playbook = Path(directory) / 'check.yml'
            playbook.write_text(yaml.safe_dump([{
                'hosts': 'localhost', 'connection': 'local', 'gather_facts': False,
                'vars': {**{key: value for key, value in DEFAULTS.items() if key.startswith(prefix)},
                         'uye_deploy_telemetry_enabled': True,
                         'uye_deploy_postgres_offsite_secrets_path': directory + '/none'},
                'tasks': [{'ansible.builtin.include_tasks': 'case.yml', 'loop': [case[1] for case in cases],
                           'loop_control': {'index_var': 'number', 'label': '{{ number }}'}, 'vars': {
                               key: "{{ item['%s'] | default(%r) }}" % (key, DEFAULTS.get(key, ''))
                               for key in [*self.COMPLETE, *self.KEY, prefix + 'ca']} | {
                               'uye_deploy_telemetry_enabled': "{{ item['uye_deploy_telemetry_enabled'] | default(true) }}"}}]}]))
            (Path(directory) / 'case.yml').write_text(yaml.safe_dump([{
                'block': [{'ansible.builtin.include_tasks': str(ROLE / 'tasks/postgres-offsite-check.yml')},
                          {'ansible.builtin.copy': {'dest': directory + '/{{ number }}', 'mode': '0600',
                                                    'content': 'ok {{ uye_deploy_postgres_offsite }}'}}],
                'rescue': [{'ansible.builtin.copy': {'dest': directory + '/{{ number }}', 'mode': '0600',
                                                     'content': '{{ ansible_failed_result.msg }}'}}]}]))
            result = subprocess.run(['ansible-playbook', '-i', 'localhost,', str(playbook)], cwd=ROOT, capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            for number, (name, settings, error) in enumerate(cases):
                with self.subTest(name):
                    got = (Path(directory) / str(number)).read_text()
                    self.assertIn(error or f'ok {self.COMPLETE.items() <= settings.items()}', got)
            for value in self.KEY.values():
                self.assertNotIn(value, result.stdout + result.stderr)

    def test_the_key_comes_from_the_keychain_and_stays_hidden(self):
        play = yaml.safe_load((ROOT / 'playbooks/postgres.yml').read_text())[0]
        names = [task['name'] for task in play['pre_tasks']]
        read = play['pre_tasks'][0]
        self.assertEqual(read['ansible.builtin.command']['argv'], ['security', 'find-generic-password', '-s', '{{ item }}', '-w'])
        self.assertEqual((read['delegate_to'], read['become'], read['no_log']), ('localhost', False, True))
        self.assertTrue(play['pre_tasks'][1]['no_log'])
        self.assertLess(names.index('Check the settings of the offsite copies'),
                        names.index('Stop executor timer before changing its Postgres target table'))
        # A storage that is down must not leave the timer stopped.
        names = [task['name'] for task in play['tasks']]
        self.assertLess(names.index('Re-enable executor timer after backup succeeds'),
                        names.index('Send the backups to the offsite storage'))
        block = next(task['block'] for task in yaml.safe_load((ROLE / 'tasks/postgres-offsite.yml').read_text()) if 'block' in task)
        store = next(task for task in block if task['name'] == 'Store the write-only key when supplied')
        self.assertEqual((store['no_log'], store['diff'], store['vars']['ansible_pipelining']), (True, False, True))
        self.assertEqual(store['ansible.builtin.lineinfile']['mode'], '0600')

    def test_offsite_copies_are_off_by_default(self):
        settings = {key: value for key, value in DEFAULTS.items() if key.startswith('uye_deploy_postgres_offsite')}
        self.assertLessEqual({*self.COMPLETE, *self.KEY}, set(settings))
        self.assertEqual(set(settings.values()), {''})


class RecreateTest(unittest.TestCase):
    """tasks/recreate.yml applies a new manifest to the running digest."""
    DIGEST = 'ghcr.io/rwrotson/lexikon-backend@sha256:' + 'a' * 64

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.rendered = self.root / 'rendered.yml'
        self.tasks = yaml.safe_load((ROLE / 'tasks/recreate.yml').read_text())

    def script(self, secret=''):
        argv = next(t for t in self.tasks if 'ansible.builtin.command' in t)['ansible.builtin.command']['argv']
        self.assertEqual(argv[:4], ['flock', '-w', '900', '/var/lib/uye-deploy/lock'])
        docker = self.root / 'docker'
        docker.write_text(f'#!/bin/sh\necho "$@" > {self.root}/argv\necho "$POSTGRES_PASSWORD" > {self.root}/secret\n')
        docker.chmod(0o755)
        return subprocess.run([*argv[4:7], 'sh', str(COMPOSE / 'lexikon-backend.yml'), str(self.rendered), 'lexikon', 'backend', secret],
                              env={'PATH': f'{self.root}:/usr/bin:/bin'}, capture_output=True, text=True)

    def test_the_running_digest_moves_into_the_new_manifest(self):
        self.rendered.write_text(f'services:\n  backend:\n    image: {self.DIGEST}\n    networks: [postgres]\n')
        result = self.script()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.rendered.read_text(),
                         (COMPOSE / 'lexikon-backend.yml').read_text().replace('__UYE_VERIFIED_IMAGE__', self.DIGEST))
        self.assertEqual(self.rendered.stat().st_mode & 0o777, 0o600)
        self.assertIn('--pull never', (self.root / 'argv').read_text())

    def test_a_compose_secret_reaches_only_the_environment(self):
        """Without it Compose would start postgres-backup with no superuser password."""
        before = f'services:\n  backend:\n    image: {self.DIGEST}\n'
        self.rendered.write_text(before)
        path = self.root / 'postgres-superuser'
        for content in (None, ''):
            if content is not None:
                path.write_text(content)
            self.assertNotEqual(self.script(f'POSTGRES_PASSWORD={path}').returncode, 0)
            self.assertEqual(self.rendered.read_text(), before)
        path.write_text('a' * 64 + '\n')
        self.assertEqual(self.script(f'POSTGRES_PASSWORD={path}').returncode, 0)
        self.assertEqual((self.root / 'secret').read_text(), 'a' * 64 + '\n')
        self.assertNotIn('a' * 64, (self.root / 'argv').read_text())
        # Several, as Grafana has: each reaches the environment, and one missing file stops all.
        second = self.root / 'second'
        both = f'OTHER={second} POSTGRES_PASSWORD={path}'
        self.assertNotEqual(self.script(both).returncode, 0)
        second.write_text('b' * 64 + '\n')
        self.assertEqual(self.script(both).returncode, 0)
        self.assertEqual((self.root / 'secret').read_text(), 'a' * 64 + '\n')
        tasks = yaml.safe_load((ROLE / 'tasks/postgres-offsite.yml').read_text())
        given = next(t['vars'] for t in tasks if t.get('ansible.builtin.include_tasks') == 'recreate.yml')
        declared = next(i for i in VARS['uye_deploy_group_postgres']['images'] if i['key'] == 'pg-backup')['secrets']
        self.assertEqual([given['uye_deploy_recreate_secret']], ['='.join(pair) for pair in declared.items()])

    def test_nothing_starts_without_a_signed_digest(self):
        before = 'services:\n  backend:\n    image: ghcr.io/rwrotson/lexikon-backend:latest\n'
        self.rendered.write_text(before)
        self.assertNotEqual(self.script().returncode, 0)
        self.assertEqual(self.rendered.read_text(), before)
        self.assertFalse((self.root / 'argv').exists())

    def test_only_a_changed_manifest_or_environment_recreates(self):
        task = next(t for t in self.tasks if 'ansible.builtin.set_fact' in t)
        expression = task['ansible.builtin.set_fact']['uye_deploy_recreate_needed'].strip()[2:-2]
        manifest = (COMPOSE / 'lexikon-backend.yml').read_text()
        env = jinja2.Environment()
        # Ansible keeps backslashes in template literals; plain Jinja would interpret them.
        expression = expression.replace('\\', '\\\\')
        env.filters.update(b64decode=lambda value: base64.b64decode(value).decode(), bool=bool,
                           regex_replace=lambda value, pattern, new: re.sub(pattern, new, value))

        def needed(text, env_changed=False, exists=True, **template):
            return env.compile_expression(expression)(
                uye_deploy_recreate_stat={'stat': {'exists': exists}}, uye_deploy_recreate_env_changed=env_changed,
                uye_deploy_recreate_raw={'content': base64.b64encode(text.encode()).decode()},
                uye_deploy_recreate_manifest='lexikon-backend.yml',
                lookup=lambda _, path: (ROLE / 'files' / path).read_text().rstrip(), **template)

        current = manifest.replace('__UYE_VERIFIED_IMAGE__', self.DIGEST)
        self.assertFalse(needed(current))
        self.assertTrue(needed(current, env_changed=True))
        self.assertTrue(needed(current.replace('aliases: [lexikon-api]', 'aliases: []')))
        self.assertFalse(needed(current, env_changed=True, exists=False))
        # A template has no file under files/compose; its text comes from the caller.
        backup = render_backup(offsite=False)
        running = backup.replace('__UYE_VERIFIED_IMAGE__', 'ghcr.io/uye-ltd/pg-backup@sha256:' + 'a' * 64)
        self.assertFalse(needed(running, uye_deploy_recreate_text=backup.rstrip()))
        self.assertTrue(needed(running, uye_deploy_recreate_text=render_backup(offsite=True).rstrip()))
        # The networks of the Keycloak login must not wait for the next release of uyepress.
        running = render_uyepress(login=False).replace('__UYE_VERIFIED_IMAGE__', 'ghcr.io/uye-ltd/uyepress-server@sha256:' + 'a' * 64)
        self.assertFalse(needed(running, uye_deploy_recreate_text=render_uyepress(login=False).rstrip()))
        self.assertTrue(needed(running, uye_deploy_recreate_text=render_uyepress(login=True).rstrip()))


class TargetsTemplateTest(unittest.TestCase):
    def groups(self, **flags):
        catalog = yaml.safe_load((ROLE / 'vars/main.yml').read_text())
        order = ['postgres', 'uye_mail', 'uye_mail_server', 'keycloak', 'observability', 'telemetry', 'mongodb', 'rabbitmq']
        active = [catalog[f'uye_deploy_group_{name}'] for name in order if flags.get(name)]
        active += [catalog['uye_deploy_group_edge'], catalog['uye_deploy_group_portainer']]
        if flags.get('uyepress'):
            active.append(catalog['uye_deploy_group_uyepress'])
        for name in ('uyeradio', 'uyecast', 'uyecat', 'proxy_service', 'trawl', 'uye_gate', 'filebrowser', 'lexikon', 'shm', 'navidrome', 'plex'):
            if flags.get(name):
                active.append(catalog[f'uye_deploy_group_{name}'])
        # Ansible resolves the variable; plain Jinja would keep its name.
        for group in active:
            if group['name'] in ('uyecast', 'uyecat'):
                group['github_repo'] = catalog[f"uye_deploy_{group['name']}_github_repo"]
        if flags.get('tg_alerter'):
            active.insert(active.index(catalog['uye_deploy_group_portainer']) + 1, catalog['uye_deploy_group_tg_alerter'])
        return json.loads(render(ROLE / 'templates/targets.json.j2', uye_deploy_active_groups=active))

    def test_all_groups_render_in_reconcile_order_and_pass_allowlist(self):
        targets = self.groups(postgres=True, uye_mail=True, uye_mail_server=True, keycloak=True, observability=True, telemetry=True, mongodb=True, rabbitmq=True,
                              tg_alerter=True, uyepress=True, uyeradio=True, uyecast=True, uyecat=True, proxy_service=True, trawl=True, uye_gate=True, filebrowser=True, lexikon=True, shm=True, navidrome=True, plex=True)
        self.assertEqual([group['name'] for group in targets['groups']],
                         ['infra-postgres', 'uye-mail', 'uye-mail-server', 'infra-keycloak', 'infra-observability', 'infra-telemetry',
                          'infra-mongodb', 'infra-rabbitmq', 'infra-edge', 'infra-portainer', 'tg-alerter', 'uyepress', 'uyeradio',
                          'uyecast', 'uyecat', 'proxy-service',
                          'infra-trawl', 'uye-gate', 'filebrowser', 'lexikon', 'shm', 'navidrome-hub', 'plex-hub'])
        with patch.object(executor, 'read_json', return_value=targets), patch.object(executor, 'trusted'):
            self.assertEqual(len(executor.allowlist()), 23)
        for group in targets['groups']:
            for item in group['images']:
                if item['key'] == 'keycloak-config':
                    self.assertEqual(item, {'key': 'keycloak-config', 'repo': 'ghcr.io/uye-ltd/keycloak-config'})
                    continue
                self.assertEqual(set(item) - {'secrets'}, {'key', 'repo', 'project', 'service', 'manifest', 'health'})
                name = Path(item['manifest']).name
                self.assertTrue((COMPOSE / name).exists() or (TEMPLATES / (name + '.j2')).exists(), name)

    def test_personal_exceptions_reject_other_sources_workflows_and_targets(self):
        for field, value in (
            ('name', 'another-personal-group'), ('github_repo', 'rwrotson/other'),
            ('workflow', 'ci.yml'), ('repo', 'ghcr.io/rwrotson/shm-api'),
            ('project', 'another-project'), ('service', 'mosquitto'), ('health', 'running'),
            ('manifest', '/etc/uye-deploy/compose/shm-api.yml'),
        ):
            targets = self.groups(lexikon=True, shm=True)
            group = targets['groups'][-2]
            mapping = group if field in group else group['images'][0]
            mapping[field] = value
            with self.subTest(field=field), patch.object(executor, 'read_json', return_value=targets), \
                 patch.object(executor, 'trusted'):
                with self.assertRaises(executor.DeployError):
                    executor.allowlist()

    def test_secrets_are_declared_per_image(self):
        targets = self.groups(postgres=True, observability=True)
        secrets = {item['key']: item.get('secrets') for group in targets['groups'] for item in group['images']}
        self.assertEqual(secrets['postgres'], {'POSTGRES_PASSWORD': '/etc/uye-deploy/secrets/postgres-superuser'})
        self.assertEqual(secrets['pg-backup'], {'POSTGRES_PASSWORD': '/etc/uye-deploy/secrets/postgres-superuser'})
        self.assertEqual(set(secrets['grafana']), {'GRAFANA_ADMIN_PASSWORD', 'GRAFANA_SECRET_KEY',
                                                   'GRAFANA_OAUTH_CLIENT_SECRET', 'GRAFANA_TG_ALERTER_SECRET'})
        self.assertIsNone(secrets['prometheus'])

    def test_uyepress_group_uses_deploy_workflow_in_service_order(self):
        group = self.groups(postgres=True, uyepress=True)['groups'][-1]
        self.assertEqual((group['name'], group['github_repo'], group['workflow']),
                         ('uyepress', 'uye-ltd/uyepress', 'deploy.yml'))
        self.assertEqual([(i['key'], i['service'], i['project']) for i in group['images']],
                         [('server', 'uyepress-server', 'uyepress'), ('client', 'uyepress-client', 'uyepress')])

    def test_uyeradio_group_starts_the_server_before_its_readers(self):
        group = self.groups(uyeradio=True)['groups'][-1]
        self.assertEqual((group['name'], group['github_repo'], group['workflow']), ('uyeradio', 'uye-ltd/uyeradio', 'deploy.yml'))
        self.assertEqual([(i['key'], i['repo'], i['service']) for i in group['images']],
                         [(k, f'ghcr.io/uye-ltd/uyeradio-{k}', f'uyeradio-{k}') for k in ('icecast', 'server', 'liquidsoap', 'client')])

    def test_a_run_cannot_silently_drop_an_installed_group(self):
        names = [task['name'] for task in yaml.safe_load((ROLE / 'tasks/main.yml').read_text())]
        # Only the input check and the selection of groups come first: neither touches the server.
        self.assertEqual(names[:3], ['Require executor inputs', 'Select enabled release groups',
                                     'Keep the installed release groups'])
        block = yaml.safe_load((ROLE / 'tasks/guard.yml').read_text())[1]['block']
        task = next(task for task in block if 'ansible.builtin.set_fact' in task)
        expression = task['ansible.builtin.set_fact']['uye_deploy_dropped_groups'].strip()[2:-2]
        env = jinja2.Environment()
        env.filters.update(b64decode=lambda value: base64.b64decode(value).decode(), from_json=json.loads)
        env.tests['in'] = lambda value, items: value in items

        env.filters.update(bool=bool, ternary=lambda value, yes, no: yes if value else no)

        def dropped(installed, active, remove='', login=False, wanted=False):
            content = json.dumps({'groups': [{'name': name} for name in installed]}).encode()
            return env.compile_expression(expression)(
                uye_deploy_installed_content={'content': base64.b64encode(content).decode()},
                uye_deploy_active_groups=[{'name': name} for name in active], uye_deploy_remove_groups=remove,
                uye_deploy_installed_uyepress_login={'rc': 0 if login else 1}, uye_deploy_uyepress_keycloak_login=wanted)

        self.assertEqual(dropped(['infra-edge', 'shm', 'plex-hub'], ['infra-edge']), ['shm', 'plex-hub'])
        self.assertEqual(dropped(['infra-edge'], ['infra-edge', 'plex-hub']), [])
        self.assertEqual(dropped(['infra-edge', 'shm', 'plex-hub'], ['infra-edge'], 'plex-hub'), ['shm'])
        self.assertEqual(dropped(['infra-edge', 'shm', 'plex-hub'], ['infra-edge'], 'shm,plex-hub'), [])
        # The Keycloak login of uyepress: a run without the flag would take it away.
        name = 'uyepress-keycloak-login'
        self.assertEqual(dropped(['infra-edge', 'shm'], ['infra-edge'], login=True), ['shm', name])
        self.assertEqual(dropped(['infra-edge'], ['infra-edge'], login=True, wanted=True), [])
        self.assertEqual(dropped(['infra-edge'], ['infra-edge'], login=False, wanted=True), [])
        self.assertEqual(dropped(['infra-edge'], ['infra-edge'], name, login=True), [])
        look = next(task for task in block if task['name'] == 'Look for the Keycloak login of uyepress')
        self.assertEqual(look['ansible.builtin.command']['argv'],
                         ['grep', '-q', '^APP_SITES__UYEPRESS__', '{{ uye_deploy_uye_gate_env_path }}'])
        self.assertIs(look['check_mode'], False)
        self.assertTrue(all(key.startswith('APP_SITES__UYEPRESS__') for key in VARS['uye_deploy_uye_gate_uyepress_env']))

    def test_disabled_groups_are_absent_and_vault_is_gone(self):
        targets = self.groups()
        self.assertEqual([group['name'] for group in targets['groups']], ['infra-edge', 'infra-portainer'])
        self.assertNotIn('vault', (ROLE / 'vars/main.yml').read_text().lower())


if __name__ == '__main__':
    unittest.main()
