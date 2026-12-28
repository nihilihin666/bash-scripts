"""Railway setup with a private PATH, fake installer and offline CLI."""
import shutil

from support import ScriptTest

SCRIPT = 'os/omarchy/setup/omarchy-setup-02-dev-railway.sh'


class RailwaySetupTests(ScriptTest):
    def setUp(self):
        super().setUp()
        for key in ('RAILWAY_HOME', 'RAILWAY_BIN_DIR', 'RAILWAY_NO_AUTO_UPDATE'):
            self.env.pop(key, None)
        for tool in ('bash', 'cat', 'cp', 'mkdir', 'mktemp', 'rm', 'tar'):
            (self.bin / tool).symlink_to(shutil.which(tool))
        self.log = self.work / 'railway.log'
        self.env.update(PATH=str(self.bin), LOG=str(self.log))
        self.cli = self.home / '.railway/bin/railway'
        self.skill = self.home / '.codex/skills/use-railway/SKILL.md'
        self.stub = self.command('cloud-cli', '''
echo "$*" >> "$LOG"
[[ $RAILWAY_NO_AUTO_UPDATE == 1 ]] || exit 99
case "$*" in
  --version) echo 'railway 5.91.2' ;;
  'skills install --help') echo 'Usage: railway skills install --agent <AGENT>' ;;
  'skills install --agent codex')
    case "$SKILL_RESULT" in
      fail) exit 7 ;;
      missing) exit 0 ;;
    esac
    dir="$HOME/.codex/skills/use-railway"
    mkdir -p "$dir"
    echo 'name: use-railway' > "$dir/SKILL.md" ;;
  *) exit 99 ;;
esac
''')
        self.command('curl', '''
echo download >> "$LOG"
[[ $* == *https://railway.com/install.sh ]] || exit 99
while [[ $# -gt 0 && $1 != -o ]]; do shift; done
[[ $# -ge 2 ]] || exit 99
cat > "$2" <<'INSTALLER'
echo install >> "$LOG"
[[ $# == 3 && $1 == --yes && $2 == --bin-dir ]] || exit 99
[[ $FAIL_INSTALL != 1 ]] || exit 7
cp "$PATH/cloud-cli" "$3/railway"
INSTALLER
exit "${DOWNLOAD_STATUS:-0}"
''')

    def setup_script(self, *args, expected=0):
        return self.bash(SCRIPT, 'require_omarchy() { :; }; main "$@"',
                         *args, expected=expected)

    def test_fresh_install_and_rerun_before_shell_restart(self):
        checks = ['--version', 'skills install --help']
        for run in (1, 2):
            result = self.setup_script()
            self.assertTrue(self.cli.is_file())
            self.assertTrue(self.skill.stat().st_size)
            self.assertEqual(self.log.read_text().splitlines(),
                             ['download', 'install', *checks, 'skills install --agent codex']
                             + checks * (run - 1))
            self.assertIn('Restart Codex', result.stdout)
            for cmd in ('--version', 'login', 'login --browserless', 'whoami',
                        'list', 'link', 'status'):
                self.assertIn(f'   railway {cmd}\n', result.stdout)
            link = result.stdout.index('railway link')
            prompt = result.stdout.index('? Select a service (optional) <esc to skip>', link)
            skip = result.stdout.index('Press ESC to skip (preferred)', prompt)
            self.assertIn('railway status', result.stdout[skip:])
            self.assertFalse(list(self.work.glob('tmp.*')))

    def test_next_steps_only_prints_instructions_without_prerequisites(self):
        result = self.bash(SCRIPT, 'main "$@"', '--next-steps')
        self.assertEqual(result.stderr, '')
        self.assertTrue(result.stdout.startswith('Next steps\n'))
        self.assertNotIn('setup completed', result.stdout)
        self.assertIn('Press ESC to skip (preferred)', result.stdout)
        name = '--name "Identifier-Name-For-Project-And-OS"'
        first = result.stdout.index(f'railway ssh keys add --key "$HOME/.ssh/id_ed25519.pub" {name}\n')
        error = result.stdout.index('Key not found', first)
        retry = result.stdout.index(f'railway ssh keys add {name}\n', error)
        self.assertIn('   railway ssh keys list\n', result.stdout[retry:])
        self.bash(SCRIPT, 'main "$@"', '--next-steps', '--unknown', expected=2)
        self.assertFalse(self.log.exists())
        self.assertEqual(list(self.home.iterdir()), [])
        self.assertTrue(self.setup_script().stdout.endswith('Railway setup completed\n\n' + result.stdout))

    def test_previews_and_bad_arguments_do_no_work(self):
        for installed in (False, True):
            if installed:
                shutil.copy(self.stub, self.bin / 'railway')
                self.skill.parent.mkdir(parents=True)
                self.skill.write_text('local copy')
            before = self.snapshot(self.home)
            result = self.setup_script('--dry-run')
            self.assertIn('[plan]', result.stdout)
            self.assertEqual('install --agent codex' in result.stdout, not installed)
            self.setup_script('--dry-run', '--unknown', expected=2)
            self.assertEqual(self.snapshot(self.home), before)
            self.assertFalse(self.log.exists())

    def test_cli_on_path_and_skill_failure_recovery(self):
        shutil.copy(self.stub, self.bin / 'railway')
        for failure in ('fail', 'missing'):
            self.env['SKILL_RESULT'] = failure
            result = self.setup_script(expected=1)
            self.assertIn('SKILL.md', result.stderr)
            self.assertNotIn('setup completed', result.stdout)
        self.env.pop('SKILL_RESULT')
        self.setup_script()
        self.assertTrue(self.skill.exists())
        self.assertNotIn('download', self.log.read_text())
        self.assertFalse(self.cli.exists())

    def test_conflict_or_incompatible_cli_is_preserved(self):
        for body in ("echo 'Railway Timetable'", "echo 'railway 4.0.0'"):
            cli = self.command('railway', body)
            before = cli.read_bytes()
            result = self.setup_script(expected=1)
            self.assertIn('[failed]', result.stderr)
            self.assertEqual(cli.read_bytes(), before)
            self.assertFalse(self.log.exists())

    def test_partial_download_never_runs_and_installer_failure_stops_setup(self):
        self.env['DOWNLOAD_STATUS'] = '22'
        self.setup_script(expected=1)
        self.assertEqual(self.log.read_text().splitlines(), ['download'])
        self.env.pop('DOWNLOAD_STATUS')
        self.env['FAIL_INSTALL'] = '1'
        result = self.setup_script(expected=1)
        self.assertNotIn('setup completed', result.stdout)
        self.assertEqual(self.log.read_text().splitlines(), ['download', 'download', 'install'])
        self.assertFalse(list(self.work.glob('tmp.*')))

    def test_custom_directory_and_installer_probe_collision(self):
        directory = self.home / 'custom bin'
        directory.mkdir()
        self.env['RAILWAY_BIN_DIR'] = str(directory)
        probe = directory / 'test.txt'
        probe.write_text('keep')
        result = self.setup_script(expected=1)
        self.assertIn('test.txt', result.stderr)
        self.assertEqual(probe.read_text(), 'keep')
        self.assertNotIn('install', self.log.read_text())
        probe.unlink()
        self.setup_script()
        self.assertTrue((directory / 'railway').exists())
        self.assertFalse(self.cli.exists())
