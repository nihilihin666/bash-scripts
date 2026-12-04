"""Regression coverage for devices that expose no development ports."""
import subprocess

from support import ROOT, ScriptTest


class ScanLocalIPsTests(ScriptTest):
    def test_arp_responders_appear_with_or_without_port_checks(self):
        self.command('sudo', 'exec "$@"\n')
        self.command('hostnamectl', r'''[[ $# == 2 && $1 == set-hostname ]] || exit 99
printf '%s\n' "$2" > "$HOME/hostname"
''')
        self.command('hostname', 'cat "$HOME/hostname"\n')
        (self.home / 'hostname').write_text('old-name\n')
        self.command('avahi-resolve-address', 'exit 1\n')
        self.command('ip', """
case "$*" in
    "-4 route"*) echo 'default via 192.168.50.1 dev eth0' ;;
    "-o -4 addr"*) echo '2: eth0 inet 192.168.50.33/24 scope global eth0' ;;
    "neigh show"*) exit 0 ;;
    *) exit 99 ;;
esac
""")
        self.command('nmap', r"""
case " $* " in
    *" -sn -PR "*)
        cat <<'SCAN'
Nmap scan report for fedora.local (192.168.50.234)
Host is up.
MAC Address: CA:81:C4:41:74:95 (Unknown)
Nmap scan report for 192.168.50.235
Host is up.
MAC Address: 02:00:00:00:00:35 (Unknown)
SCAN
        ;;
    *" -sT "*)
        while [[ $1 != -p ]]; do shift; done
        printf '%s\n' "$2" > "$HOME/scanned-ports"
        while [[ $1 != -oG ]]; do shift; done
        printf 'Host: 192.168.50.234 ()\tPorts: 8025/open/tcp//unknown///\n' > "$2"
        ;;
    *) exit 99 ;;
esac
""")
        default_ports = '80,443,1025,3000,3001,3306,4200,4321,5000,5173,5174,5432,6379,8000,8025,8080,8888,9000,9001,27017'
        for options, expected_ports in (
            ([], None), (['--ports'], default_ports), (['--ports', '8025'], '8025'),
            (['--identify-as', 'dev-box', '--ports', '8025'], '8025'),
        ):
            with self.subTest(options=options):
                result = subprocess.run(
                    ['bash', str(ROOT / 'scan-local-ips.sh'), *options],
                    env=self.env, cwd=self.work, text=True, capture_output=True,
                    timeout=10, check=True,
                )
                expected_name = 'dev-box' if '--identify-as' in options else 'old-name'
                self.assertIn(f'This computer: {expected_name} (192.168.50.33', result.stdout)
                self.assertIn('fedora.local', result.stdout)
                self.assertIn('192.168.50.235', result.stdout)
                self.assertIn('02:00:00:00:00:35', result.stdout)
                self.assertEqual('8025' in result.stdout, bool(options))
                scanned_ports = self.home / 'scanned-ports'
                if expected_ports is None:
                    self.assertFalse(scanned_ports.exists())
                else:
                    self.assertEqual(scanned_ports.read_text().strip(), expected_ports)
                    scanned_ports.unlink()
