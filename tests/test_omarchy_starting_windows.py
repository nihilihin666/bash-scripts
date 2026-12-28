"""Tests for the optional Omarchy workspace launcher using a private session."""
import json
from pathlib import Path
import subprocess

from support import ScriptTest

BASE = 'os/omarchy/setup/omarchy-setup-01-base.sh'


class StartingWindowsTests(ScriptTest):
    def setUp(self):
        super().setUp()
        self.env['HYPRLAND_INSTANCE_SIGNATURE'] = 'fixture'
        self.binding = Path(self.env['XDG_CONFIG_HOME']) / 'hypr/bindings.lua'
        self.binding.parent.mkdir(parents=True)
        self.close_binding = 'o.bind("SUPER + Q", "Close window", hl.dsp.window.close())\n'
        self.binding.write_text(self.close_binding)
        self.launcher = self.home / '.local/bin/omarchy-starting-windows'
        self.command('hyprctl', '''
case "$1" in
  reload) exit 0 ;;
  configerrors) if [[ -n "$INVALID_CONFIG" ]]; then echo "invalid binding"; fi ;;
  *) exit 99 ;;
esac
''')

    def test_opt_in_and_idempotent_update(self):
        offer = 'dry_run=0; offer_starting_windows'
        declined = self.bash(BASE, offer, stdin='\n')
        self.assertIn('Replace SUPER+W with starting windows?', declined.stderr)
        self.assertIn('1 Helium · 2 ChatGPT · 3 T3 Code · 4 Kitty · 9 Brave · 10 KeePassXC',
                      declined.stderr)
        self.assertIn('[y/N]', declined.stderr)
        self.assertFalse(self.launcher.exists())
        self.bash(BASE, 'dry_run=1; offer_starting_windows', stdin='y\n')
        self.assertFalse(self.launcher.exists())
        self.bash(BASE, offer, stdin='y\n')
        original = self.launcher.read_bytes()
        self.launcher.write_text('old launcher\n')
        self.bash(BASE, offer, stdin='yes\n')
        self.assertEqual(self.launcher.read_bytes(), original)
        self.assertEqual(self.binding.read_text().count('o.rebind("SUPER + W"'), 1)
        self.assertIn(self.close_binding, self.binding.read_text())

    def test_rolls_back_if_binding_validation_fails(self):
        self.env['INVALID_CONFIG'] = '1'
        result = self.bash(BASE, 'dry_run=0; offer_starting_windows', stdin='y\n', expected=1)
        self.assertIn('invalid binding', result.stderr)
        self.assertFalse(self.launcher.exists())
        self.assertEqual(self.binding.read_text(), self.close_binding)

    def test_moves_existing_windows_skips_missing_and_reports_launch_failure(self):
        self.bash(BASE, 'dry_run=0; offer_starting_windows', stdin='y\n')
        clients = self.work / 'clients'
        launches = self.work / 'launches'
        moves = self.work / 'moves'
        windows = [
            ('0x1', 8, 'helium', 'helium'),
            ('0x2', 8, 'helium', 'chrome-chatgpt.com__-Default'),
            ('0x3', 4, 'kitty', 'org.omarchy.codex'),
            ('0x4', 7, 'kitty', 'kitty'),
            ('0x5', 1, 'editor', 'editor'),
            ('0x6', 8, 'music', 'music'),
        ]
        records = [
            {'address': address, 'workspace': {'id': workspace}, 'class': cls, 'initialClass': initial}
            for address, workspace, cls, initial in windows
        ]
        records.append({'address': '0x8', 'workspace': {'id': -98, 'name': 'special:qconsole'},
                        'class': 'kitty', 'initialClass': 'kitty'})
        clients.write_text(json.dumps(records))
        self.env.update(CLIENTS=str(clients), LAUNCHES=str(launches), MOVES=str(moves))
        self.command('hyprctl', r'''
if [[ $* == '-j clients' ]]; then
  cat "$CLIENTS"
elif [[ $1 == eval ]]; then
  python3 - "$2" <<'PY'
import json
import os
from pathlib import Path
import re
import sys
workspace, address = re.search(r'workspace = "(\d+)".*address:(0x[0-9a-f]+)', sys.argv[1]).groups()
path = Path(os.environ["CLIENTS"])
clients = json.loads(path.read_text())
for client in clients:
    if client["address"] == address:
        client["workspace"]["id"] = int(workspace)
path.write_text(json.dumps(clients))
with open(os.environ["MOVES"], "a") as log:
    print(workspace, address, file=log)
PY
  echo ok
else
  exit 99
fi
''')
        self.command('helium-browser', 'echo helium >> "$LAUNCHES"; exit 1')
        self.command('brave', 'echo brave >> "$LAUNCHES"; exit 1')
        self.command('notify-send', 'exit 0')
        self.command('flatpak', 'exit 1')
        self.command('keepassxc', '''
echo keepassxc >> "$LAUNCHES"
jq '. + [{"address":"0x7","workspace":{"id":8},"class":"keepassxc"}]' "$CLIENTS" > "$CLIENTS.new"
mv "$CLIENTS.new" "$CLIENTS"
''')
        # Isolate application lookup even on machines that have a host T3 Code.
        self.launcher.write_text(self.launcher.read_text().replace(
            '\tt3code\n', '\tfixture-app-that-is-missing\n'))
        first = subprocess.run([self.launcher], env=self.env, capture_output=True,
                               text=True, timeout=10, check=True)
        self.assertEqual(first.stderr, 'Could not launch Brave.\n')
        placed = {window['address']: window['workspace']['id']
                  for window in json.loads(clients.read_text())}
        self.assertEqual(placed, {'0x1': 1, '0x2': 2, '0x3': 5, '0x4': 4,
                                  '0x5': 5, '0x6': 5, '0x7': 10, '0x8': -98})
        self.assertCountEqual(launches.read_text().splitlines(), ['brave', 'keepassxc'])
        original_moves = moves.read_text()
        subprocess.run([self.launcher], env=self.env, capture_output=True,
                       text=True, timeout=10, check=True)
        self.assertEqual(moves.read_text(), original_moves)
        self.assertCountEqual(launches.read_text().splitlines(), ['brave', 'keepassxc', 'brave'])

        # With only the console left as a terminal, Super+W should start regular Kitty.
        clients.write_text(json.dumps([window for window in json.loads(clients.read_text())
                                       if window['address'] not in ('0x3', '0x4')]))
        self.command('codex', 'exit 0')
        self.command('omarchy-agent', 'echo agent >> "$LAUNCHES"; exit 1')
        self.command('kitty', '''
echo kitty >> "$LAUNCHES"
jq '. + [{"address":"0x9","workspace":{"id":8},"class":"kitty"}]' "$CLIENTS" > "$CLIENTS.new"
mv "$CLIENTS.new" "$CLIENTS"
''')
        launches.write_text('')
        subprocess.run([self.launcher], env=self.env, capture_output=True,
                       text=True, timeout=10, check=True)
        self.assertCountEqual(launches.read_text().splitlines(), ['brave', 'kitty'])
        self.assertEqual(moves.read_text(), original_moves + '4 0x9\n')

    def test_waits_for_browser_and_rechecks_late_windows(self):
        self.bash(BASE, 'dry_run=0; offer_starting_windows', stdin='y\n')
        self.env['TRACE'] = str(self.work / 'trace')
        self.command('omarchy-cmd-default-browser', 'echo helium.desktop')
        self.command('helium-browser', 'echo browser >> "$TRACE"; echo diagnostic >&2')
        self.command('omarchy-launch-webapp', 'echo web >> "$TRACE"')
        self.command('notify-send', 'exit 1')
        self.command('hyprctl', r'''
if [[ $1 == eval ]]; then
  echo "move $2" >> "$TRACE"
  echo ok
  exit
fi
echo poll >> "$TRACE"
n=$(grep -c ^poll "$TRACE")
printf '[{"address":"0xa","class":"kitty","workspace":{"id":4}},
{"address":"0xb","class":"brave","workspace":{"id":9}},
{"address":"0xc","class":"keepassxc","workspace":{"id":10}},
{"address":"0xd","class":"t3code","workspace":{"id":3}}'
if (( n >= 3 )); then
  if (( n == 3 )); then echo mapped >> "$TRACE"; fi
  printf ',{"address":"0x1","class":"helium","workspace":{"id":1}}'
fi
if (( n >= 5 )); then
  printf ',{"address":"0x2","class":"chrome-chatgpt.com__-Default","workspace":{"id":2}}'
fi
if (( n >= 7 )); then
  printf ',{"address":"0x3","class":"helium","workspace":{"id":%d}}' "$((n < 9 ? 5 : 1))"
fi
echo ']'
''')
        result = subprocess.run([self.launcher], env=self.env, capture_output=True,
                                text=True, timeout=10, check=True)
        self.assertEqual(result.stderr, '')
        trace = (self.work / 'trace').read_text().splitlines()
        self.assertEqual([line for line in trace if line in ('browser', 'mapped', 'web')],
                         ['browser', 'mapped', 'web'])
        moves = [line for line in trace if line.startswith('move ')]
        self.assertEqual(len(moves), 2)
        for move in moves:
            self.assertIn('address:0x3', move)
            self.assertIn('workspace = "1"', move)
        log = Path(self.env['XDG_RUNTIME_DIR']) / 'omarchy-starting-windows.log'
        self.assertIn('diagnostic', log.read_text())
