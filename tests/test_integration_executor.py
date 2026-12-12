"""Real Docker project test; enable with UYE_RUN_DOCKER_INTEGRATION=1."""
import importlib.machinery
import importlib.util
import json
import os
import socket
import subprocess
import tempfile
import time
import unittest
import urllib.request
from pathlib import Path
from unittest.mock import patch

SCRIPT = Path(__file__).resolve().parents[1] / 'roles/uye_deploy/files/uye-deploy'
loader = importlib.machinery.SourceFileLoader('uye_deploy_integration', str(SCRIPT))
spec = importlib.util.spec_from_loader(loader.name, loader)
module = importlib.util.module_from_spec(spec)
loader.exec_module(module)
SHA = 'a' * 40
NEXT_SHA = 'b' * 40


def docker(*args):
    return subprocess.run(['docker', *args], check=True, capture_output=True, text=True).stdout


@unittest.skipUnless(os.environ.get('UYE_RUN_DOCKER_INTEGRATION') == '1', 'requires disposable Docker daemon')
class RealDockerTest(unittest.TestCase):
    def test_fixed_digest_updates_only_allowlisted_service(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'rendered').mkdir()
            with socket.socket() as sock:
                sock.bind(('127.0.0.1', 0))
                port = sock.getsockname()[1]
            suffix = str(os.getpid())
            registry = 'uye-registry-' + suffix
            other = 'uye-unrelated-' + suffix
            volume = 'uye-volume-' + suffix
            project = 'uye-test-' + suffix
            repo = f'localhost:{port}/allowed'
            context = root / 'context'
            context.mkdir()
            (context / 'Dockerfile').write_text(
                'FROM alpine:3.20\nRUN touch /ready\nHEALTHCHECK CMD test -f /ready\nCMD ["sleep", "600"]\n')
            manifest = root / 'allowed.yml'
            manifest.write_text('services:\n  allowed:\n    image: __UYE_VERIFIED_IMAGE__\n'
                                '    volumes: [data:/data]\n'
                                '    healthcheck:\n      test: [CMD, test, -f, /ready]\n'
                                '      interval: 2s\n      timeout: 2s\n      retries: 5\n'
                                'volumes:\n  data:\n    external: true\n    name: ' + volume + '\n')
            evil = root / 'checkout-hook.sh'
            marker = root / 'executed'
            evil.write_text('#!/bin/sh\ntouch ' + str(marker) + '\n')
            try:
                docker('run', '-d', '--name', registry, '-p', f'127.0.0.1:{port}:5000', 'registry:2')
                for _ in range(30):
                    try:
                        urllib.request.urlopen(f'http://127.0.0.1:{port}/v2/', timeout=2).close()
                        break
                    except Exception:
                        time.sleep(1)
                else:
                    self.fail('local registry did not start')
                docker('volume', 'create', volume)
                docker('run', '--rm', '-v', f'{volume}:/data', 'alpine:3.20',
                       'sh', '-c', 'echo marker > /data/marker')
                unrelated = docker('run', '-d', '--name', other, 'alpine:3.20', 'sleep', '600').strip()
                docker('build', '-q', '--label', 'org.opencontainers.image.revision=' + SHA,
                       '-t', f'{repo}:{SHA}', str(context))
                docker('push', f'{repo}:{SHA}')
                docker('tag', f'{repo}:{SHA}', f'{repo}:latest')
                docker('push', f'{repo}:latest')
                digests = json.loads(docker('image', 'inspect', f'{repo}:{SHA}'))[0]['RepoDigests']
                digest = next(value.split('@', 1)[1] for value in digests if value.startswith(repo + '@'))
                item = {'key': 'allowed', 'repo': repo, 'project': project, 'service': 'allowed',
                        'manifest': str(manifest), 'health': 'healthy'}
                group = {'name': 'uye-test', 'github_repo': 'uye-ltd/test', 'workflow': 'ci.yml',
                         'images': [item]}
                with patch.object(module, 'STATE', root), patch.object(module, 'COMPOSE_DIR', root), \
                     patch.object(module, 'trusted', return_value=None), \
                     patch.object(module, 'head', return_value=SHA), \
                     patch.object(module, 'signature', return_value=digest):
                    self.assertEqual(module.reconcile(group)['result'], 'ok')
                container_id = docker('compose', '--project-name', project, '-f',
                                      str(root / 'rendered' / f'{project}-allowed.yml'), 'ps', '-q', 'allowed').strip()
                inspected = json.loads(docker('inspect', container_id))[0]
                self.assertEqual(inspected['Config']['Image'], repo + '@' + digest)
                self.assertEqual(inspected['State']['Health']['Status'], 'healthy')
                self.assertEqual(docker('run', '--rm', '-v', f'{volume}:/data', 'alpine:3.20',
                                        'cat', '/data/marker').strip(), 'marker')
                self.assertEqual(docker('inspect', '--format', '{{.Id}}', other).strip(), unrelated)
                self.assertFalse(marker.exists())
                with patch.object(module, 'STATE', root), patch.object(module, 'COMPOSE_DIR', root), \
                     patch.object(module, 'trusted', return_value=None), \
                     patch.object(module, 'head', return_value=NEXT_SHA), \
                     patch.object(module, 'forward', return_value=True), \
                     patch.object(module, 'signature', side_effect=module.DeployError('unsigned')):
                    with self.assertRaisesRegex(module.DeployError, 'unsigned'):
                        module.reconcile(group)
                self.assertEqual(docker('inspect', '--format', '{{.Id}}', container_id).strip(), inspected['Id'])
            finally:
                subprocess.run(['docker', 'compose', '--project-name', project, '-f',
                                str(root / 'rendered' / f'{project}-allowed.yml'), 'down'],
                               capture_output=True, check=False)
                for name in (other, registry):
                    subprocess.run(['docker', 'rm', '-f', name], capture_output=True, check=False)
                subprocess.run(['docker', 'volume', 'rm', '-f', volume], capture_output=True, check=False)


if __name__ == '__main__':
    unittest.main()
