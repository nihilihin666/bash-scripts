"""Private Bash fixtures for Fedora setup. No privileged commands."""
from support import ScriptTest

BASE = 'os/fedora/setup/fedora-setup-01-base.sh'
DEV = 'os/fedora/setup/fedora-setup-03-dev.sh'

USER = '''
ORIGINAL_HOME=$HOME
ORIGINAL_USER=fixture
runuser() {
    [[ $1 == -u && $2 == fixture && $3 == -- ]] || exit 98
    shift 3
    "$@"
}
'''


class FedoraBoundaryTests(ScriptTest):
    def test_bashrc_edited_as_user_and_symlinks_refused(self):
        bashrc = self.home / '.bashrc'
        outside = self.work / 'unrelated'
        outside.write_text('unchanged')
        bashrc.symlink_to(outside)
        self.bash(BASE, USER + 'configure_shell_tools', expected=1)
        self.assertEqual(outside.read_text(), 'unchanged')
        bashrc.unlink()
        self.bash(BASE, USER + 'configure_shell_tools; configure_shell_tools')
        self.assertEqual(bashrc.read_text().count('export PATH="$HOME/.local/bin:$PATH"'), 1)

    def test_user_commands_and_flatpak_drop_root_state(self):
        self.command('flatpak', '''
[[ "$1" == --user ]] || exit 1
[[ -z "${XDG_DATA_HOME+x}${XDG_CONFIG_HOME+x}${XDG_CACHE_HOME+x}${XDG_RUNTIME_DIR+x}${XDG_STATE_HOME+x}${DBUS_SESSION_BUS_ADDRESS+x}${FLATPAK_USER_DIR+x}" ]]
''')
        self.env.update(XDG_STATE_HOME='/mock/state', FLATPAK_USER_DIR='/mock/flatpak',
                        DBUS_SESSION_BUS_ADDRESS='mock')
        self.bash(DEV, USER + '''
is_flatpak_app_installed fixture
run_as_original_user flatpak --user
[[ "$(run_as_original_user printenv HOME)" == "$ORIGINAL_HOME" ]]
''')

    def test_docker_checks_complete_package_set_before_removals(self):
        for mode in ('failed', 'empty', 'partial', 'complete'):
            with self.subTest(mode=mode):
                result = self.bash(DEV, '''
mode=$1
docker() { exit 98; }
rpm() { [[ $2 == podman-docker ]]; }
ensure_docker_repo() { :; }
ensure_pkg() { if [[ $1 == docker-ce ]]; then echo install; exit 0; fi; }
ask_yes_no() { return 0; }
dnf() {
    case "$*" in
        --version) echo dnf5 ;;
        *repoquery*)
            case "$mode" in
                failed) return 1 ;;
                empty) return 0 ;;
                partial) if [[ $4 == docker-ce ]]; then echo docker-ce; fi ;;
                complete) echo "$4" ;;
            esac ;;
        remove*) echo removed ;;
        *) exit 98 ;;
    esac
}
install_docker
''', mode)
                self.assertEqual('removed' in result.stdout, mode == 'complete')
