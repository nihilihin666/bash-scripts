"""Check portable scripts' Omarchy paths without installs or downloads."""
from support import ScriptTest


class OmarchyCompatibilityTests(ScriptTest):
    def test_existing_packaged_downloader_skips_pipx_and_self_update(self):
        self.command('ffmpeg', 'exit 99')
        self.command('yt-dlp', 'exit 99')
        self.command('pacman', '[[ "$1" == -Qo ]]')
        result = self.bash('youtube-download.sh', '''
detect_package_manager() { echo omarchy; }
install_os_packages() { return 99; }
ensure_base_requirements
ensure_yt_dlp
upgrade_yt_dlp
''', expected=1)
        self.assertIn('omarchy update', result.stderr)

    def test_arch_downloader_maps_commands_to_package_names(self):
        result = self.bash('youtube-download.sh', '''
detect_package_manager() { echo pacman; }
command_exists() { return 1; }
install_os_packages() { printf '%s\\n' "$@"; }
ensure_base_requirements
''')
        self.assertEqual(result.stdout.splitlines()[1:], ['python', 'ffmpeg', 'python-pipx'])

    def test_mise_codex_dispatches_without_npm(self):
        wrapper = self.home / 'mise/command-wrappers/bin/codex'
        wrapper.parent.mkdir(parents=True)
        wrapper.write_text('#!/bin/bash\necho codex-mise\n')
        wrapper.chmod(0o755)
        self.env['MISE_DATA_DIR'] = str(self.home / 'mise')
        self.env['PATH'] = str(wrapper.parent) + ':' + self.env['PATH']
        self.command('mise', '''
[[ "$PWD" == / ]] || exit 99
case "$*" in
  'which codex') exit 0 ;;
  'upgrade codex') echo 'upgraded codex' ;;
  *) exit 99 ;;
esac
''')
        result = self.bash('codex-update.sh', 'require_normal_user() { :; }; main')
        self.assertEqual(result.stdout.splitlines(), ['upgraded codex', 'codex-mise'])

    def test_image_preview_and_no_install_use_omarchy_package_names(self):
        code = '''
detect_distribution() { DISTRO_ID=omarchy; }
imagemagick_available() { return 1; }
exiv2_available() { return 1; }
find_srgb_profile() { SRGB_PROFILE=; }
install_missing_packages() { exit 99; }
TO_SRGB=1
DRY_RUN=$1
AUTO_INSTALL=0
ensure_dependencies
'''
        for preview in ('0', '1'):
            with self.subTest(preview=preview):
                result = self.bash('image.sh', code, preview, expected=1)
                self.assertIn('omarchy pkg add imagemagick exiv2 ghostscript',
                              result.stdout + result.stderr)

    def test_directory_tree_and_launcher_use_omarchy_installer(self):
        tree = self.bash('other/dir-tree.sh', '''
tree_available=0
command() { (( tree_available )); }
detect_os() { echo omarchy; }
omarchy() { [[ "$*" == "pkg add tree" ]]; }
ensure_tree
''')
        self.assertIn('tree not found', tree.stdout)
        launcher = self.bash('t3code.sh', '''
detect_pkg_manager() { echo omarchy; }
have_cmd() { [[ "$1" != jq ]]; }
omarchy() { printf '%s\\n' "$*"; }
install_required_tools
''')
        self.assertIn('pkg add jq', launcher.stdout)

    def test_system_info_uses_arch_package_mappings(self):
        result = self.bash('system-info.sh', '''
have_cmd() { return 1; }
omarchy() { printf '%s\\n' "$*"; }
install_missing_tools omarchy ''
''')
        self.assertIn('pkg add inxi pciutils lshw mesa-utils util-linux procps-ng usbutils',
                      result.stdout)
