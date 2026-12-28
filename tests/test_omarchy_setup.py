"""Exercise Omarchy setup with mocked package operations and private configs."""
import json
from pathlib import Path

from support import ScriptTest

BASE = 'os/omarchy/setup/omarchy-setup-01-base.sh'
DEV = 'os/omarchy/setup/omarchy-setup-02-dev.sh'
UPDATE = 'os/omarchy/omarchy-update-all.sh'
APPLICATIONS = 'keepassxc firefox librewolf helium-browser-bin brave-bin zen-browser-bin'


class OmarchySetupTests(ScriptTest):
    def setUp(self):
        super().setUp()
        self.installed = self.work / 'installed'
        self.installed.touch()
        self.install_log = self.work / 'installs'
        self.env.update(INSTALLED=str(self.installed), INSTALL_LOG=str(self.install_log))
        self.config = Path(self.env['XDG_CONFIG_HOME']) / 'omarchy/shell.json'
        self.defaults = self.work / 'omarchy/config/omarchy/shell.json'
        self.defaults.parent.mkdir(parents=True)
        self.stock = {'version': 1, 'idle': {'lock': 300, 'screensaver': 150}, 'bar': {'position': 'top'}}
        self.defaults.write_text(json.dumps(self.stock))
        self.env['OMARCHY_PATH'] = str(self.work / 'omarchy')
        self.env['XDG_STATE_HOME'] = str(self.work / 'state')
        self.command('xdg-settings', '[[ "$*" == "get default-web-browser" ]] && echo firefox.desktop')
        self.command('pacman', '[[ $# == 3 && $1 == -Qq && $2 == -- ]] && grep -Fxq -- "$3" "$INSTALLED"')
        self.command('flatpak', '[[ $# == 2 && $1 == info && $2 == "${FLATPAK_APP:-}" ]]')
        self.command('omarchy', '''
printf '%s\n' "$*" >> "$INSTALL_LOG"
case "$*" in
  'install browser firefox') package=firefox ;;
  'install browser brave') package=brave-bin ;;
  'install browser zen') package=zen-browser-bin ;;
  'pkg add '*) package=$3 ;;
  *) exit 99 ;;
esac
[[ "$package" != "${FAIL_PACKAGE:-}" ]] || exit 1
printf '%s\n' "$package" >> "$INSTALLED"
if [[ "$package" == blender ]]; then
  cat > "${0%/*}/blender" <<'STUB'
#!/usr/bin/env bash
echo "$*" >> "$HOME/../blender-log"
[[ "$1" != "${FAIL_BLENDER:-}" ]]
STUB
  chmod +x "${0%/*}/blender"
fi
if [[ "$package" == jujutsu ]]; then
  cat > "${0%/*}/jj" <<'STUB'
#!/usr/bin/env bash
case "$*" in
  --version) echo 'jj mock' ;;
  'config list user') [[ $PWD == / && ${BROKEN_JJ_CONFIG:-0} == 0 ]] ;;
  'config get user.name') [[ $PWD == / ]] && echo 'Test User' ;;
  *) exit 1 ;;
esac
STUB
  chmod +x "${0%/*}/jj"
fi
if [[ "$package" == visual-studio-code-bin ]]; then
  printf '#!/usr/bin/env bash\n[[ "$*" == --version ]]\n' > "${0%/*}/code"
  chmod +x "${0%/*}/code"
fi
''')

    def setup_script(self, script, *args, **kwargs):
        return self.bash(script, '''
require_omarchy() { :; }
command() {
  case "$*" in
    '-v openrgb'|'-v dolphin'|'-v doublecmd'|'-v gimp'|'-v krita'|'-v kdenlive'|'-v geany'|'-v qbittorrent'|'-v signal-desktop') return 1 ;;
    '-v smartctl'|'-v mc'|'-v gwenview') return 1 ;;
    '-v jj') [[ -x "${PATH%%:*}/jj" ]]; return ;;
    '-v blender') [[ -x "${PATH%%:*}/blender" ]]; return ;;
    '-v code') [[ -x "${PATH%%:*}/code" ]]; return ;;
  esac
  builtin command "$@"
}
offer_plymouth_keypad() { :; }
keep_browser_theme_policies_off() { :; }
offer_default_file_manager() { :; }
offer_gwenview_default() { :; }
configure_micro_editor() { :; }
configure_micro_markdown() { :; }
configure_keyboard_options() { :; }
offer_starting_windows() { :; }
offer_sudoless_docker() { :; }
main "$@"
''', *args, **kwargs)

    def packages(self, names, *, additional_apps=True):
        if additional_apps:
            names += ' gimp krita kdenlive geany qbittorrent signal-desktop smartmontools mc'
        self.installed.write_text(''.join(f'{name}\n' for name in names.split()))

    def test_bash_history_preserves_options_and_skips_leading_spaces(self):
        rc = self.home / '.bashrc'
        setup = 'dry_run=$1; configure_bash_history'
        self.bash(BASE, setup, '1')
        self.assertFalse(rc.exists())
        rc.write_text('# custom settings')
        self.bash(BASE, setup, '0')
        installed = rc.read_text()
        self.assertTrue(installed.startswith('# custom settings\n'))
        self.bash(BASE, setup, '0')
        self.assertEqual(rc.read_text(), installed)
        for before, after in [('', 'ignorespace'), ('ignoreboth', 'ignoreboth'),
                              ('erasedups', 'erasedups:ignorespace'),
                              ('ignorespace:erasedups', 'ignorespace:erasedups')]:
            result = self.bash(BASE, 'HISTCONTROL=$1; source ~/.bashrc; echo "$HISTCONTROL"', before)
            self.assertEqual(result.stdout.strip(), after)

    def test_keyboard_options_dry_run_rollback_and_rerun(self):
        config = Path(self.env['XDG_CONFIG_HOME']) / 'hypr/input.lua'
        config.parent.mkdir(parents=True)
        original = 'hl.config({ input = { kb_layout = "gb", follow_mouse = 1 } })\n'
        config.write_text(original)
        self.env['HYPRLAND_INSTANCE_SIGNATURE'] = 'mock'
        self.command('hyprctl', '''
case "$*" in
  reload) exit 0 ;;
  configerrors) [[ ${INVALID_INPUT:-0} == 0 ]] || echo 'invalid input.lua' ;;
  'getoption input:kb_options') echo 'str: caps:none,grp:alts_toggle' ;;
  'getoption input:follow_mouse') echo "int: ${FOLLOW_MOUSE:-0}" ;;
  'getoption input:float_switch_override_focus') echo "int: ${FLOAT_FOCUS:-0}" ;;
  *) exit 99 ;;
esac
''')
        code = 'dry_run=$1; configure_keyboard_options'
        self.bash(BASE, code, 1)
        self.assertEqual(config.read_text(), original)
        self.env['INVALID_INPUT'] = '1'
        self.bash(BASE, code, 0, expected=1)
        self.assertEqual(config.read_text(), original)
        del self.env['INVALID_INPUT']
        self.env['FOLLOW_MOUSE'] = '1'
        self.bash(BASE, code, 0, expected=1)
        self.assertEqual(config.read_text(), original)
        del self.env['FOLLOW_MOUSE']
        self.bash(BASE, code, 0)
        contents = config.read_text()
        previous_config, _, _ = contents.rpartition('\nhl.config({ input = { follow_mouse = 0,')
        self.assertTrue(previous_config.startswith(original))
        config.write_text(previous_config)
        self.bash(BASE, code, 0)
        self.assertEqual(config.read_text(), contents)
        result = self.bash(BASE, code, 0)
        self.assertIn('overrides are already in place', result.stdout)
        self.assertEqual(config.read_text(), contents)
        self.assertTrue(contents.startswith(original))
        self.assertEqual(contents.count('options[#options + 1] = "caps:none"'), 1)
        self.assertIn('options[#options + 1] = "grp:alts_toggle"', contents)
        self.assertEqual(contents.count('follow_mouse = 0'), 1)
        old_config = contents.replace(', float_switch_override_focus = 0', '')
        config.write_text(old_config)
        self.env['FLOAT_FOCUS'] = '1'
        self.bash(BASE, code, 0, expected=1)
        self.assertEqual(config.read_text(), old_config)
        del self.env['FLOAT_FOCUS']
        self.bash(BASE, code, 0)
        self.assertEqual(config.read_text().count('bash-scripts: click-to-focus'), 1)
        self.assertIn('float_switch_override_focus = 0', config.read_text())

    def test_updater_only_offers_firmware_after_system_update_succeeds(self):
        self.command('omarchy', '''
printf '%s\\n' "$*" >> "$INSTALL_LOG"
case "$*" in
  'update -y')
    [[ ${OMARCHY_UPDATE_UNATTENDED:-0} == 1 ]] || exit 99
    exit "${SYSTEM_STATUS:-0}"
    ;;
  'update firmware') exit "${FIRMWARE_STATUS:-0}" ;;
  *) exit 99 ;;
esac
''')
        code = 'require_omarchy() { :; }; main "$@"'
        self.bash(UPDATE, code, '--dry-run', stdin='yes\n')
        self.assertFalse(self.install_log.exists())

        self.env['SYSTEM_STATUS'] = '7'
        failed = self.bash(UPDATE, code, stdin='yes\n', expected=7)
        self.assertNotIn('[y/N]', failed.stderr)
        self.assertEqual(self.install_log.read_text(), 'update -y\n')
        del self.env['SYSTEM_STATUS']

        for answer in ('\n', '', 'no\n'):
            self.bash(UPDATE, code, stdin=answer)
        self.assertEqual(self.install_log.read_text(), 'update -y\n' * 4)

        self.env['FIRMWARE_STATUS'] = '8'
        self.bash(UPDATE, code, stdin='yes\n', expected=8)
        self.assertEqual(self.install_log.read_text(), 'update -y\n' * 5 + 'update firmware\n')

    def test_blender_offer_and_verification(self):
        code = '''
dry_run=$1
command() {
  if [[ "$*" == '-v blender' ]]; then
    [[ -x "${PATH%%:*}/blender" ]]
  else
    builtin command "$@"
  fi
}
offer_blender
'''
        log = self.work / 'blender-log'
        plan = self.bash(BASE, code, 1, stdin='yes\n')
        self.assertIn('Ask whether to install Blender', plan.stdout)
        self.assertEqual(plan.stderr, '')
        declined = self.bash(BASE, code, 0, stdin='\n')
        self.assertIn('Install Blender? [y/N]', declined.stderr)
        self.assertIn('Blender was declined', declined.stdout)
        self.assertFalse(self.install_log.exists())
        self.assertFalse(log.exists())

        self.env['FAIL_PACKAGE'] = 'blender'
        failed = self.bash(BASE, code, 0, stdin='y\n', expected=1)
        self.assertIn('[failed] Blender installation', failed.stderr)
        self.assertFalse(log.exists())
        del self.env['FAIL_PACKAGE']
        self.install_log.unlink()

        self.bash(BASE, code, 0, stdin='yes\n')
        self.bash(BASE, code, 1)
        self.assertEqual(log.read_text().splitlines(), [
            '--version',
            '--background --factory-startup --python-exit-code 1 '
            '--python-expr import bpy; print(bpy.app.version_string)',
        ])
        for flag, message in (('--version', 'command-line'), ('--background', 'background Python and bpy')):
            self.env['FAIL_BLENDER'] = flag
            result = self.bash(BASE, code, 0, expected=1)
            self.assertIn('[failed] Blender ' + message, result.stderr)
            self.assertNotIn('Install Blender?', result.stderr)
        self.assertEqual(self.install_log.read_text(), 'pkg add blender\n')

    def test_required_and_optional_desktop_app_installs(self):
        self.packages(APPLICATIONS + ' restic openrgb dolphin doublecmd-qt6', additional_apps=False)
        result = self.setup_script(BASE, '--dry-run', stdin='\nyes\n')
        self.assertIn('[plan] Install GIMP.', result.stdout)
        self.assertIn('[plan] Install Krita.', result.stdout)
        self.assertIn('Ask whether to install Kdenlive', result.stdout)
        self.assertIn('[plan] Install Geany.', result.stdout)
        self.assertIn('Ask whether to install qBittorrent', result.stdout)
        self.assertIn('Ask whether to install Signal Desktop', result.stdout)
        self.assertIn('Ask whether to install Blender', result.stdout)
        self.assertIn('[plan] Install smartmontools.', result.stdout)
        self.assertIn('[plan] Install Midnight Commander.', result.stdout)
        self.assertFalse(self.install_log.exists())

        self.env['FAIL_PACKAGE'] = 'gimp'
        result = self.setup_script(BASE, stdin='\n\n\n\n', expected=1)
        self.assertIn('[failed] GIMP installation', result.stderr)
        self.assertIn('Installed Krita', result.stdout)
        self.assertIn('Kdenlive was declined', result.stdout)
        self.assertIn('Installed Geany', result.stdout)
        self.assertIn('qBittorrent was declined', result.stdout)
        self.assertIn('Signal Desktop was declined', result.stdout)
        self.assertEqual(self.install_log.read_text(),
                         'pkg add gimp\npkg add krita\npkg add geany\npkg add smartmontools\npkg add mc\n')

        del self.env['FAIL_PACKAGE']
        self.setup_script(BASE, stdin='yes\nyes\nyes\n')
        result = self.setup_script(BASE, stdin='\n')
        self.assertIn('Kdenlive is already installed', result.stdout)
        self.assertIn('qBittorrent is already installed', result.stdout)
        self.assertIn('Signal Desktop is already installed', result.stdout)
        self.assertIn('smartmontools is already installed', result.stdout)
        self.assertIn('Midnight Commander is already installed', result.stdout)
        self.assertEqual(self.install_log.read_text(),
                         'pkg add gimp\npkg add krita\npkg add geany\npkg add smartmontools\npkg add mc\n'
                         'pkg add gimp\npkg add kdenlive\npkg add qbittorrent\n'
                         'pkg add signal-desktop\n')

    def test_micro_markdown_default_uses_user_launcher(self):
        data = Path(self.env['XDG_DATA_HOME'])
        entry = data / 'applications/micro-omarchy.desktop'
        self.command('update-desktop-database', '[[ "$*" == "$XDG_DATA_HOME/applications" ]]')
        self.command('xdg-mime', '''
case "$*" in
  'query default text/markdown')
    if [[ -f "$INSTALL_LOG" ]]; then echo micro-omarchy.desktop; else echo obsidian.desktop; fi ;;
  'default micro-omarchy.desktop text/markdown')
    [[ -f "$XDG_DATA_HOME/applications/micro-omarchy.desktop" ]] || exit 99
    printf '%s\\n' "$*" >> "$INSTALL_LOG" ;;
  *) exit 99 ;;
esac
''')
        code = 'dry_run=$1; configure_micro_markdown'
        self.bash(BASE, code, 1)
        self.assertFalse(data.exists())
        result = self.bash(BASE, code, 0)
        self.assertIn('Previous Markdown handler: obsidian.desktop', result.stdout)
        contents = entry.read_text()
        self.assertIn('Exec=/usr/bin/omarchy launch tui micro -- %F\n', contents)
        self.assertIn('Terminal=false\nMimeType=text/markdown;text/plain;\n', contents)
        inode = entry.stat().st_ino
        self.bash(BASE, code, 0)
        self.assertEqual(entry.stat().st_ino, inode)
        self.assertEqual(self.install_log.read_text(), 'default micro-omarchy.desktop text/markdown\n')

    def test_micro_default_requires_a_working_install_and_backs_up_once(self):
        state = self.home / '.local/state/omarchy/defaults/editor'
        state.parent.mkdir(parents=True)
        state.write_text('nvim\n')
        self.command('omarchy', '''
case "$*" in
  'pkg add micro')
    printf '%s\\n' "$*" >> "$INSTALL_LOG"
    [[ ${MICRO_INSTALL_FAIL:-0} == 0 ]] || exit 1
    touch "${0%/*}/micro"
    chmod +x "${0%/*}/micro"
    ;;
  'default editor') cat "$HOME/.local/state/omarchy/defaults/editor" ;;
  *) exit 99 ;;
esac
''')
        code = '''
command() {
  if [[ "$*" == '-v micro' ]]; then
    [[ -x "${PATH%%:*}/micro" ]]
  else
    builtin command "$@"
  fi
}
dry_run=$1
configure_micro_editor
'''
        self.bash(BASE, code, 1)
        self.assertFalse(self.install_log.exists())
        self.assertEqual(state.read_text(), 'nvim\n')
        self.env['MICRO_INSTALL_FAIL'] = '1'
        self.bash(BASE, code, 0, expected=1)
        self.assertEqual(state.read_text(), 'nvim\n')
        del self.env['MICRO_INSTALL_FAIL']
        self.bash(BASE, code, 0)
        self.bash(BASE, code, 0)
        self.assertEqual(state.read_text(), 'micro\n')
        backup, = state.parent.glob('editor.backup-*')
        self.assertEqual(backup.read_text(), 'nvim\n')
        self.assertEqual(self.install_log.read_text(), 'pkg add micro\npkg add micro\n')

    def test_file_manager_selection_updates_and_rolls_back_both_settings(self):
        config = Path(self.env['XDG_CONFIG_HOME'])
        binding = config / 'hypr/bindings.lua'
        binding.parent.mkdir(parents=True)
        original = '-- user bindings\n'
        binding.write_text(original)
        mimeapps = config / 'mimeapps.list'
        mimeapps.write_text('org.gnome.Nautilus.desktop\n')
        data = Path(self.env['XDG_DATA_HOME'])
        (data / 'applications').mkdir(parents=True)
        (data / 'applications/org.kde.dolphin.desktop').touch()
        self.env.update(XDG_DATA_DIRS=str(self.work / 'empty-data'),
                        HYPRLAND_INSTANCE_SIGNATURE='mock')
        self.command('xdg-open', 'exit 99')
        self.command('xdg-mime', '''
case "$1" in
  query) cat "$XDG_CONFIG_HOME/mimeapps.list" ;;
  default) printf '%s\\n' "$2" > "$XDG_CONFIG_HOME/mimeapps.list" ;;
esac
''')
        self.command('hyprctl', '''
if [[ "$1" == configerrors && ${BIND_ERROR:-0} == 1 ]]; then
  echo 'Invalid binding'
fi
''')
        code = 'dry_run=$1; offer_default_file_manager'
        self.bash(BASE, code, 1, stdin='2\n')
        self.bash(BASE, code, 0, stdin='3\n\n')
        self.assertEqual(binding.read_text(), original)
        self.assertEqual(mimeapps.read_text(), 'org.gnome.Nautilus.desktop\n')
        self.env['BIND_ERROR'] = '1'
        self.bash(BASE, code, 0, stdin='2\n', expected=1)
        self.assertEqual(binding.read_text(), original)
        self.assertEqual(mimeapps.read_text(), 'org.gnome.Nautilus.desktop\n')
        del self.env['BIND_ERROR']
        self.bash(BASE, code, 0, stdin='2\n')
        self.bash(BASE, code, 0, stdin='2\n')
        self.assertEqual(mimeapps.read_text(), 'org.kde.dolphin.desktop\n')
        self.assertEqual(binding.read_text().count('xdg-open "$HOME"'), 1)

    def test_browser_theme_cleanup_preserves_other_policies(self):
        chromium = self.work / 'chromium'
        brave = self.work / 'brave'
        chrome = self.work / 'chrome'
        for directory in (chromium, brave, chrome):
            directory.mkdir()
        generated = '{"BrowserThemeColor":"#121212","BrowserColorScheme":"device"}'
        managed = [chromium / 'color.json', brave / 'color.json']
        for path in managed:
            path.write_text(generated)
        custom = chrome / 'color.json'
        custom.write_text('{"BrowserThemeColor":"#ffffff","PasswordManagerEnabled":false}')
        security = chromium / 'security.json'
        security.write_text('{"PasswordManagerEnabled":false}')
        code = '''
dry_run=$1
shift
browser_theme_policy_cleaner | python3 - "$dry_run" "$@"
'''
        result = self.bash(BASE, code, 1, *managed)
        self.assertIn('[plan]', result.stdout)
        self.assertTrue(all(path.exists() for path in managed))
        self.assertFalse(self.install_log.exists())
        self.bash(BASE, code, 0, *managed, custom, expected=1)
        self.assertTrue(all(not path.exists() for path in managed))
        self.assertIn('PasswordManagerEnabled', custom.read_text())
        self.assertIn('PasswordManagerEnabled', security.read_text())
        self.bash(BASE, code, 0, *managed)
        self.assertFalse(self.install_log.exists())

    def test_browser_theme_watch_installs_and_starts_even_without_policies(self):
        result = self.bash(BASE, '''
sudo() {
  case "$1 $2" in
    'install -D') cat "$6" > "$HOME/cleaner.py" ;;
    'install -m') cp -- "$7" "$8" "$HOME/" ;;
    'systemctl daemon-reload'|'systemctl enable')
      printf '%s\\n' "$*" >> "$INSTALL_LOG" ;;
    *) return 99 ;;
  esac
}
dry_run=0
keep_browser_theme_policies_off /etc/chromium/policies/managed/color.json
''')
        name = 'bash-scripts-browser-theme-policy'
        self.assertIn('cleanup is active', result.stdout)
        watch = (self.home / (name + '.path')).read_text()
        service = (self.home / (name + '.service')).read_text()
        self.assertIn('PathChanged=/etc/chromium/policies/managed/color.json', watch)
        self.assertIn('WantedBy=multi-user.target', service)
        self.assertIn(' 0 /etc/chromium/policies/managed/color.json', service)
        self.assertEqual(self.install_log.read_text().splitlines(), [
            'systemctl daemon-reload', f'systemctl enable --now {name}.path {name}.service',
        ])

    def test_base_dry_run_changes_nothing(self):
        self.packages('keepassxc librewolf-bin')
        self.env['FLATPAK_APP'] = 'app.zen_browser.zen'
        result = self.setup_script(BASE, '--dry-run', stdin='yes\nyes\n')
        self.assertIn('LibreWolf is already installed', result.stdout)
        self.assertIn('Ask whether to install native Zen', result.stdout)
        self.assertIn('Ask whether to install Restic', result.stdout)
        self.assertIn('Ask whether to install OpenRGB', result.stdout)
        self.assertIn('Ask whether to install Dolphin', result.stdout)
        self.assertIn('Ask whether to install Double Commander', result.stdout)
        self.assertFalse(self.install_log.exists())
        self.assertFalse(self.config.parent.exists())
        self.assertEqual(result.stderr, '')

    def test_helium_default_is_offered_after_install_and_requires_confirmation(self):
        self.packages(APPLICATIONS.replace('helium-browser-bin', '') +
                      ' restic openrgb dolphin doublecmd-qt6')
        self.env.update(BROWSER='other-browser', XDG_CURRENT_DESKTOP='Hyprland')
        browser_log = self.work / 'browser-default'
        self.command('xdg-settings', """
[[ ! -v BROWSER && ${XDG_CURRENT_DESKTOP-unset} == '' ]] || exit 99
case "$*" in
  'get default-web-browser') echo "${TEST_BROWSER:-firefox.desktop}" ;;
  'set default-web-browser helium.desktop') printf '%s\\n' "$*" > "$HOME/../browser-default" ;;
  *) exit 99 ;;
esac
""")
        result = self.setup_script(BASE, '--dry-run', stdin='yes\n')
        self.assertNotIn('Set Helium as the default browser?', result.stderr)
        self.assertFalse(browser_log.exists())
        result = self.setup_script(BASE, stdin='\n')
        self.assertIn('Installed Helium', result.stdout)
        self.assertIn('Set Helium as the default browser?', result.stderr)
        self.assertFalse(browser_log.exists())
        result = self.setup_script(BASE, stdin='yes\n')
        self.assertIn('prompt was already answered', result.stdout)
        self.assertFalse(browser_log.exists())
        marker = Path(self.env['XDG_STATE_HOME']) / 'bash-scripts/helium-default-answered'
        marker.unlink()
        self.env['TEST_BROWSER'] = 'helium.desktop'
        result = self.setup_script(BASE, stdin='yes\n')
        self.assertIn('Helium is already the default browser', result.stdout)
        self.assertFalse(browser_log.exists())
        self.assertFalse(marker.exists())
        del self.env['TEST_BROWSER']
        self.setup_script(BASE, stdin='yes\n')
        self.assertEqual(browser_log.read_text(), 'set default-web-browser helium.desktop\n')

    def test_file_managers_have_independent_prompts(self):
        self.packages(APPLICATIONS + ' restic openrgb')
        result = self.setup_script(BASE, stdin='\nyes\n\n')
        self.assertIn('Installed Dolphin', result.stdout)
        self.assertIn('Double Commander was declined', result.stdout)
        self.assertEqual(self.install_log.read_text(), 'pkg add dolphin\n')
        result = self.setup_script(BASE, stdin='yes\n')
        self.assertIn('Dolphin is already installed', result.stdout)
        self.assertIn('Installed Double Commander', result.stdout)
        self.assertEqual(self.install_log.read_text(), 'pkg add dolphin\npkg add doublecmd-qt6\n')

    def test_openrgb_requires_confirmation_and_skips_installed_package(self):
        self.packages(APPLICATIONS + ' restic dolphin doublecmd-qt6')
        result = self.setup_script(BASE, stdin='\n')
        self.assertIn('Install OpenRGB to control lighting on supported RGB devices?', result.stderr)
        self.assertIn('OpenRGB was declined', result.stdout)
        self.assertFalse(self.install_log.exists())

        result = self.setup_script(BASE, stdin='yes\n')
        self.assertIn('Installed OpenRGB', result.stdout)
        self.assertEqual(self.install_log.read_text(), 'pkg add openrgb\n')

        result = self.setup_script(BASE, stdin='\n')
        self.assertIn('OpenRGB is already installed', result.stdout)
        self.assertNotIn('Install OpenRGB', result.stderr)
        self.assertEqual(self.install_log.read_text(), 'pkg add openrgb\n')

    def test_base_continues_after_failure_and_rerun_retries(self):
        self.packages('keepassxc')
        self.env['FAIL_PACKAGE'] = 'brave-bin'
        result = self.setup_script(BASE, expected=1, stdin='\nyes\n')
        self.assertIn('[failed] Brave', result.stderr)
        self.assertEqual(self.install_log.read_text().splitlines(), [
            'install browser firefox', 'pkg add librewolf', 'pkg add helium-browser-bin',
            'install browser brave', 'install browser zen', 'pkg add restic',
        ])
        self.assertEqual(json.loads(self.config.read_text())['idle'],
                         {'screensaver': 1800, 'lock': 2400})
        self.assertEqual(json.loads(self.defaults.read_text()), self.stock)
        del self.env['FAIL_PACKAGE']
        self.install_log.unlink()
        self.setup_script(BASE)
        self.assertEqual(self.install_log.read_text(), 'install browser brave\n')
        self.assertEqual(list(self.config.parent.glob('shell.json.backup-*')), [])

    def test_flatpak_and_restic_default_to_no(self):
        self.packages(APPLICATIONS.replace('zen-browser-bin', ''))
        self.env['FLATPAK_APP'] = 'app.zen_browser.zen'
        result = self.setup_script(BASE, stdin='\n\n')
        self.assertIn('Keeping the Zen Flatpak', result.stdout)
        self.assertIn('Restic was declined', result.stdout)
        self.assertFalse(self.install_log.exists())
        self.setup_script(BASE, stdin='yes\nno\n')
        self.assertEqual(self.install_log.read_text(), 'install browser zen\n')

    def test_idle_updates_both_timers_and_saves_previous_config(self):
        self.packages(APPLICATIONS + ' restic')
        self.config.parent.mkdir(parents=True)
        real_config = self.work / 'dotfiles-shell.json'
        original = json.dumps({**self.stock, 'idle': {**self.stock['idle'],
                                                      'lock': 2400, 'extra': True}}).encode()
        real_config.write_bytes(original)
        real_config.chmod(0o640)
        self.config.symlink_to(real_config)
        self.setup_script(BASE)
        self.setup_script(BASE)
        self.assertTrue(self.config.is_symlink())
        self.assertEqual(real_config.stat().st_mode & 0o777, 0o640)
        self.assertEqual(json.loads(real_config.read_text()), {
            **self.stock, 'idle': {'screensaver': 1800, 'lock': 2400, 'extra': True},
        })
        backup, = self.work.glob('dotfiles-shell.json.backup-*')
        self.assertEqual(backup.read_bytes(), original)
        self.assertFalse(self.install_log.exists())

    def test_invalid_shell_config_is_preserved(self):
        self.packages(APPLICATIONS + ' restic')
        self.config.parent.mkdir(parents=True)
        configs = [
            ('{"version": 1, "idle": null}', 'must have an idle object'),
            ('{"version": 2, "idle": {"lock": 1800}}', 'must specify Omarchy Shell config version 1'),
            ('{"version": 1, "idle": {}, "idle": {}}', 'duplicate JSON key'),
        ]
        for original, error in configs:
            with self.subTest(original=original):
                self.config.write_text(original)
                for args in ((), ('--dry-run',)):
                    result = self.setup_script(BASE, *args, expected=1)
                    self.assertIn(error, result.stderr)
                    self.assertEqual(self.config.read_text(), original)
                    self.assertEqual(list(self.config.parent.iterdir()), [self.config])

    def test_idle_uses_omarchy_shell_path_and_reports_stay_awake(self):
        self.packages(APPLICATIONS.replace('firefox', 'firefox-esr') + ' restic')
        other_config = self.work / 'alternate XDG config'
        self.env['XDG_CONFIG_HOME'] = str(other_config)
        flag = self.home / '.local/state/omarchy/indicators/stay-awake'
        flag.parent.mkdir(parents=True)
        flag.touch()
        result = self.setup_script(BASE)
        self.assertIn('Firefox is already installed', result.stdout)
        self.assertIn('Stay Awake is active', result.stdout)
        self.assertEqual(json.loads(self.config.read_text())['idle'],
                         {'screensaver': 1800, 'lock': 2400})
        self.assertTrue(flag.is_file())
        self.assertFalse(other_config.exists())
        self.assertFalse(self.install_log.exists())

    def test_gwenview_default_requires_consent_and_skips_when_set(self):
        self.packages('gwenview')
        self.command('xdg-mime', '''
case "$1" in
  query) [[ ! -f "$HOME/gwenview-default" ]] || echo org.kde.gwenview.desktop ;;
  default)
    [[ "$*" == "default org.kde.gwenview.desktop image/jpeg image/png image/webp image/gif" ]] || exit 99
    touch "$HOME/gwenview-default"
    ;;
  *) exit 99 ;;
esac
''')
        code = 'dry_run=$1; offer_gwenview_default'
        marker = self.home / 'gwenview-default'
        self.bash(BASE, code, 1, stdin='y\n')
        self.bash(BASE, code, 0, stdin='n\n')
        self.assertFalse(marker.exists())
        self.bash(BASE, code, 0, stdin='y\n')
        self.assertTrue(marker.exists())
        result = self.bash(BASE, code, 0)
        self.assertEqual(result.stderr, '')

    def mock_game_tools(self, installed=''):
        self.packages(installed, additional_apps=False)
        self.command('pacman', '''
case "$1" in
  -Qq)
    [[ "$2" == -- ]] || exit 99
    shift 2
    for package in "$@"; do
      grep -Fxq -- "$package" "$INSTALLED" || exit 1
    done ;;
  -Sp)
    [[ "$2 $3 $4 $5" == "--needed --print-format %n %P --" ]] || exit 99
    [[ "$6" != "${UNAVAILABLE:-}" ]] || exit 1
    if [[ "$6" == "${NEEDS_DRIVER:-}" ]]; then echo "mesa opengl-driver"; fi
    echo "$6" ;;
  *) exit 99 ;;
esac
''')
        for tool in ('blender', 'ffmpeg', 'audacity', 'mangohud', 'qrenderdoc', 'git-lfs', 'gimp'):
            self.command(tool, 'exit 99')
        self.command('godot', '''
[[ "$*" == --version ]] || exit 99
echo godot >> "$HOME/checks"
exit "${GODOT_STATUS:-0}"
''')
        self.command('vulkaninfo', '''
[[ "$*" == --summary ]] || exit 99
echo vulkan >> "$HOME/checks"
echo "$SUMMARY"
exit "${VULKAN_STATUS:-0}"
''')
        self.env['SUMMARY'] = 'GPU0:\n  deviceType = PHYSICAL_DEVICE_TYPE_DISCRETE_GPU'

    def test_game_tools_dry_run_and_declines(self):
        self.mock_game_tools()
        code = 'dry_run=$1; offer_game_tools'
        plan = self.bash(DEV, code, 1, stdin='yes\n' * 4)
        self.assertIn('[plan] Install godot', plan.stdout)
        self.assertEqual(plan.stderr, '')
        result = self.bash(DEV, code, 0, stdin='\ny\ny\ny\n')
        self.assertEqual(result.stderr, 'Add game dev tools? [y/N] ')
        self.assertFalse(self.install_log.exists())
        self.assertFalse((self.home / 'checks').exists())
        result = self.bash(DEV, code, 0, stdin='yes\nn\ny\nn\n')
        self.assertEqual(result.stderr.count('[y/N]'), 4)
        self.assertIn('Vulkan detected a physical GPU', result.stdout)
        self.assertEqual(self.install_log.read_text(), 'pkg add vulkan-tools\n')

    def test_game_tools_partial_group_and_rerun(self):
        self.mock_game_tools('godot blender ffmpeg mangohud renderdoc git-lfs')
        code = 'dry_run=0; offer_game_tools'
        result = self.bash(DEV, code, stdin='y\nn\ny\n')
        self.assertNotIn('Add Godot?', result.stderr)
        self.assertEqual(result.stderr.count('[y/N]'), 3)
        self.assertEqual(self.install_log.read_text(), 'pkg add audacity\npkg add gimp\n')
        result = self.bash(DEV, code, stdin='y\ny\n')
        self.assertNotIn('Add other', result.stderr)
        self.install_log.unlink()
        result = self.bash(DEV, code)
        self.assertEqual(result.stderr, '')
        self.assertIn('[found] gimp installed', result.stdout)
        self.assertIn('[ready] godot', result.stdout)
        self.assertIn('physical GPU', result.stdout)
        self.assertFalse(self.install_log.exists())

    def test_game_tools_failures_continue_without_driver_changes(self):
        self.mock_game_tools('ffmpeg mangohud git-lfs')
        self.env.update(GODOT_STATUS='1', UNAVAILABLE='audacity', NEEDS_DRIVER='renderdoc',
                        FAIL_PACKAGE='blender')
        result = self.bash(DEV, 'dry_run=0; offer_game_tools', stdin='y\n' * 4, expected=1)
        self.assertIn('Could not run godot --version', result.stderr)
        self.assertIn('Could not resolve audacity', result.stderr)
        self.assertIn('Could not install blender', result.stderr)
        self.assertIn('Skipping renderdoc', result.stderr)
        self.assertIn('[ready] gimp', result.stdout)
        self.assertEqual(self.install_log.read_text().splitlines(),
                         ['pkg add godot', 'pkg add vulkan-tools', 'pkg add blender', 'pkg add gimp'])

    def test_vulkan_diagnostics_are_warnings(self):
        self.mock_game_tools()
        gpu = 'GPU0:\n deviceType = PHYSICAL_DEVICE_TYPE_INTEGRATED_GPU'
        cpu = 'GPU1:\n deviceType = PHYSICAL_DEVICE_TYPE_CPU\n deviceName = llvmpipe'
        for status, summary, warning in (
                ('1', 'ICD unavailable', 'Vulkan unavailable'),
                ('0', 'No devices', 'did not identify a physical GPU'),
                ('0', cpu, 'software renderer'),
                ('0', gpu + '\n' + cpu, 'software renderer')):
            with self.subTest(summary=summary):
                self.env.update(VULKAN_STATUS=status, SUMMARY=summary)
                result = self.bash(DEV, 'check_vulkan')
                self.assertIn(warning, result.stderr)
                self.assertIn(summary, result.stderr)
                self.assertEqual('[ready]' in result.stdout, gpu in summary)

    def test_dev_installs_jj_and_reports_identity_without_writing_it(self):
        self.command('shellcheck', '[[ "$*" == --version ]]')
        self.command('docker', '[[ "$*" == "compose version" ]]')
        self.setup_script(DEV, '--dry-run')
        self.assertFalse(self.install_log.exists())
        result = self.setup_script(DEV)
        self.assertEqual(self.install_log.read_text(), 'pkg add jujutsu\npkg add visual-studio-code-bin\n')
        self.assertIn('[ready] code', result.stdout)
        self.assertIn('[ready] jj', result.stdout)
        self.assertIn('[configured] Jujutsu user.name', result.stdout)
        self.assertIn('Set Jujutsu user.email', result.stdout)
        self.assertIn('[available] Docker Compose', result.stdout)
        self.assertFalse(Path(self.env['XDG_CONFIG_HOME']).exists())
        self.setup_script(DEV)
        self.assertEqual(self.install_log.read_text(), 'pkg add jujutsu\npkg add visual-studio-code-bin\n')

    def test_dev_docker_delegates_confirmation_and_defers_reboot(self):
        self.command('docker', 'exit 99')
        self.command('id', '''
case "$*" in
  '-un') echo developer ;;
  '-nG developer') echo "wheel ${ACCOUNT_GROUP:-}" ;;
  '-nG') echo "wheel ${SESSION_GROUP:-}" ;;
  *) exit 99 ;;
esac
''')
        self.command('omarchy', '''
[[ "$*" == "setup security sudoless docker" &&
   "$USER" == developer && "$OMARCHY_DEFER_REBOOT" == 1 ]] || exit 99
echo "$*" >> "$INSTALL_LOG"
exit "${OMARCHY_STATUS:-0}"
''')
        self.env['USER'] = 'wrong-user'
        code = 'dry_run=$1; offer_sudoless_docker'
        result = self.bash(DEV, code, 1)
        self.assertIn('[plan]', result.stdout)
        self.assertFalse(self.install_log.exists())
        self.bash(DEV, code, 0)
        self.assertEqual(self.install_log.read_text(), 'setup security sudoless docker\n')
        self.env['ACCOUNT_GROUP'] = 'docker'
        self.assertIn('Reboot', self.bash(DEV, code, 0).stdout)
        self.env['SESSION_GROUP'] = 'docker'
        self.assertEqual(self.bash(DEV, code, 0).stdout, '')
        self.assertEqual(self.install_log.read_text(), 'setup security sudoless docker\n')
        del self.env['ACCOUNT_GROUP']
        self.env['OMARCHY_STATUS'] = '7'
        self.bash(DEV, code, 0, expected=7)

    def test_dev_dry_run_does_not_execute_tools(self):
        for name in ('jj', 'shellcheck', 'docker', 'codex', 'gh', 'code'):
            self.command(name, 'echo unexpected >> "$INSTALL_LOG"\nexit 99')
        self.setup_script(DEV, '--dry-run')
        self.assertFalse(self.install_log.exists())

    def test_dev_reports_jj_config_failure_and_continues(self):
        self.env['BROKEN_JJ_CONFIG'] = '1'
        self.command('shellcheck', '[[ "$*" == --version ]]')
        result = self.setup_script(DEV, expected=1)
        self.assertIn('could not read its configuration', result.stderr)
        self.assertNotIn('Set Jujutsu', result.stdout)
        self.assertIn('[ready] shellcheck', result.stdout)

    def test_invalid_flag_is_rejected(self):
        for script in (BASE, DEV):
            with self.subTest(script=script):
                result = self.setup_script(script, '--bad', expected=2)
                self.assertIn('Unknown argument', result.stderr)
        self.assertFalse(self.install_log.exists())

    def run_keypad_step(self, contents, *, dry_run=False, answer='', expected=0, fail=False):
        config = self.work / 'vconsole.conf'
        config.write_text(contents)
        self.env['REBUILD_LOG'] = str(self.work / 'rebuilds')
        self.command('findmnt', '[[ "$*" == "--mountpoint /boot" ]]')
        self.command('limine-mkinitcpio', '''
grep '^XKBOPTIONS=' "$KEYPAD_CONFIG" >> "$REBUILD_LOG"
[[ "$REBUILD_FAIL" != 1 ]] || ! grep -q 'numpad:mac' "$KEYPAD_CONFIG"
''')
        self.env.update(KEYPAD_CONFIG=str(config), REBUILD_FAIL=str(int(fail)))
        return self.bash(BASE, '''
sudo() {
  printf 'sudo called\\n' >> "$INSTALL_LOG"
  [[ $# == 4 && $1 == python3 && $2 == - && $3 == apply && $4 == "$KEYPAD_CONFIG" ]] || return 99
  "$@"
}
dry_run=$1
offer_plymouth_keypad "$KEYPAD_CONFIG"
''', str(int(dry_run)), expected=expected, stdin=answer)

    def test_keypad_dry_run_and_decline_leave_config_and_boot_alone(self):
        original = 'XKBOPTIONS=terminate:ctrl_alt_bksp\n'
        for dry_run, answer in ((True, 'yes\n'), (False, '\n'), (False, ''), (False, 'no\n')):
            with self.subTest(dry_run=dry_run, answer=answer):
                result = self.run_keypad_step(original, dry_run=dry_run, answer=answer)
                self.assertIn('[plan]' if dry_run else 'declined', result.stdout)
                self.assertEqual((self.work / 'vconsole.conf').read_text(), original)
                self.assertFalse(self.install_log.exists())
                self.assertFalse((self.work / 'rebuilds').exists())
                self.assertFalse(list(self.work.glob('vconsole.conf.before-numpad-*')))

    def test_keypad_acceptance_preserves_options_and_rebuilds(self):
        original = 'XKBLAYOUT=gb\nXKBOPTIONS="terminate:ctrl_alt_bksp" # keep me\n'
        self.run_keypad_step(original, answer='yes\n')
        config = self.work / 'vconsole.conf'
        updated = original.replace('bksp"', 'bksp,numpad:mac"')
        self.assertEqual(config.read_text(), updated)
        self.assertIn('numpad:mac', (self.work / 'rebuilds').read_text())
        backup, = self.work.glob('vconsole.conf.before-numpad-*')
        self.assertEqual(backup.read_text(), original)
        result = self.run_keypad_step(updated, answer='yes\n')
        self.assertIn('already includes', result.stdout)
        self.assertEqual(self.install_log.read_text().splitlines(), ['sudo called'])

    def test_keypad_conflict_leaves_config_alone(self):
        original = 'XKBOPTIONS=terminate:ctrl_alt_bksp,numpad:microsoft\n'
        result = self.run_keypad_step(original, answer='yes\n')
        self.assertIn('different numpad option', result.stdout)
        self.assertEqual((self.work / 'vconsole.conf').read_text(), original)
        self.assertFalse(self.install_log.exists())

    def test_keypad_rebuild_failure_restores_config_and_rebuilds_original(self):
        original = 'XKBOPTIONS=terminate:ctrl_alt_bksp\n'
        result = self.run_keypad_step(original, answer='y\n', expected=1, fail=True)
        self.assertIn('[recovered]', result.stderr)
        self.assertEqual((self.work / 'vconsole.conf').read_text(), original)
        self.assertEqual((self.work / 'rebuilds').read_text().splitlines(),
                         ['XKBOPTIONS=terminate:ctrl_alt_bksp,numpad:mac', original.strip()])
