"""Keep the declared Docker resource list equal to what executor manifests reference."""
import ipaddress
import re
import unittest
from pathlib import Path

import yaml

ROLE = Path(__file__).resolve().parents[1] / 'roles/uye_deploy'
VARS = yaml.safe_load((ROLE / 'vars/main.yml').read_text())
# mongodb.yml.j2 is applied by playbooks/mongodb.yml, so it is not in the executor catalog.
EXTRA_MANIFESTS = {'mongodb.yml.j2': 'infra-mongodb'}
EXTERNAL = re.compile(r'^(volumes|networks):\n((?:[ \t]+.*\n|\n)*)', re.M)
ENTRY = re.compile(r'external: true\s*\n\s+name: (\S+)')


def manifest_users():
    """Return {('volumes'|'networks', name): {group, ...}} from every manifest."""
    group_of = {}
    for key, group in VARS.items():
        if key.startswith('uye_deploy_group_'):
            for image in group['images']:
                group_of[image['manifest'] + ('.j2' if image.get('template') else '')] = group['name']
    group_of.update(EXTRA_MANIFESTS)
    users = {}
    paths = list((ROLE / 'files/compose').glob('*.yml')) + list((ROLE / 'templates/compose').glob('*.j2'))
    for path in paths:
        assert path.name in group_of, f'{path.name} is not in the release catalog'
        text = path.read_text()
        for kind, body in EXTERNAL.findall(text):
            for name in ENTRY.findall(body):
                users.setdefault((kind, name), set()).add(group_of[path.name])
    return users


class ResourceListTest(unittest.TestCase):
    def declared(self):
        return {('volumes', r['name']): r for r in VARS['uye_deploy_volumes']} | {
            ('networks', r['name']): r for r in VARS['uye_deploy_networks']}

    def test_manifests_and_list_agree(self):
        users = manifest_users()
        declared = self.declared()
        self.assertEqual(set(users), set(declared))
        for key, groups in users.items():
            self.assertIn(declared[key]['owner'], groups, key)

    def test_no_duplicates_and_known_owners(self):
        for kind in ('uye_deploy_volumes', 'uye_deploy_networks'):
            names = [r['name'] for r in VARS[kind]]
            self.assertEqual(len(names), len(set(names)), kind)
            for r in VARS[kind]:
                self.assertIn(r['owner'], VARS['uye_deploy_resource_owner_enabled'])

    def test_subnets_do_not_overlap(self):
        nets = [(r['name'], ipaddress.ip_network(r['subnet'])) for r in VARS['uye_deploy_networks'] if 'subnet' in r]
        for i, (a, na) in enumerate(nets):
            for b, nb in nets[i + 1:]:
                self.assertFalse(na.overlaps(nb), f'{a} overlaps {b}')


if __name__ == '__main__':
    unittest.main()
