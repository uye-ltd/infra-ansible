"""Guest peers must stay limited to the allowed ports in the rendered wg0.conf."""
import unittest
from pathlib import Path

import jinja2
import yaml

ROOT = Path(__file__).resolve().parents[1]
ROLE = ROOT / 'roles/wireguard'
DEFAULTS = yaml.safe_load((ROLE / 'defaults/main.yml').read_text())
HOST = yaml.safe_load((ROOT / 'inventory/host_vars/uye-home.yml').read_text())


def render(**values):
    # Ansible's own settings for templates.
    env = jinja2.Environment(undefined=jinja2.StrictUndefined, trim_blocks=True, keep_trailing_newline=True)
    env.filters['bool'] = bool
    return env.from_string((ROLE / 'templates/wg0.conf.j2').read_text()).render(
        DEFAULTS | {'wireguard_nat_interface': 'eth0'} | values)


class GuestRulesTest(unittest.TestCase):
    def hooks(self, text, name):
        return [rule.strip() for line in text.splitlines() if line.startswith(f'{name} = ')
                for rule in line.split(' = ', 1)[1].split(';')]

    def test_no_guest_rules_without_a_guest_subnet(self):
        self.assertNotIn('raw', render())

    def test_guests_reach_only_the_allowed_ports(self):
        text = render(wireguard_guest_subnet='10.0.1.0/24', wireguard_guest_tcp_ports=[443, 8443])
        rules = [rule for rule in self.hooks(text, 'PostUp') if '-t raw' in rule]
        # Each rule is inserted at the top, so the last one is matched first.
        self.assertEqual(rules, [
            'iptables -t raw -I PREROUTING -i %i -s 10.0.1.0/24 -j DROP',
            'iptables -t raw -I PREROUTING -i %i -s 10.0.1.0/24 -d 10.0.0.1 -p tcp -m multiport --dports 443,8443 -j ACCEPT'])

    def test_every_rule_is_removed_on_shutdown(self):
        text = render(wireguard_guest_subnet='10.0.1.0/24')
        added = {rule.replace(' -I ', ' -A ') for rule in self.hooks(text, 'PostUp')}
        self.assertEqual({rule.replace(' -D ', ' -A ') for rule in self.hooks(text, 'PostDown')}, added)

    def test_uye_home_limits_guests_to_https(self):
        self.assertEqual(HOST['wireguard_guest_subnet'], '10.0.1.0/24')
        self.assertNotIn('wireguard_guest_tcp_ports', HOST)
        self.assertEqual(DEFAULTS['wireguard_guest_tcp_ports'], [443])


if __name__ == '__main__':
    unittest.main()
