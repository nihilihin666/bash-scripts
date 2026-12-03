"""SSH agent setup and state tests with private Unix sockets and mocked commands."""
import os
import socket
import unittest

from support import ScriptTest


class AgentTests(ScriptTest):
    def setUp(self):
        super().setUp()
        self.ssh = self.home / '.ssh'
        self.ssh.mkdir(mode=0o700)
        self.state = self.ssh / 'agent.env'
        self.sock_path = self.work / 'agent.sock'
        sock = socket.socket(socket.AF_UNIX)
        self.addCleanup(sock.close)
        sock.bind(str(self.sock_path))

    def saved_state(self, mode=0o600):
        self.state.write_text(f'SSH_AUTH_SOCK={self.sock_path}\nSSH_AGENT_PID=123\n')
        self.state.chmod(mode)

    def set_distro(self, os_id):
        (self.work / 'os-release').write_text(f'ID={os_id}\n')
        self.command('grep', '''
if [[ "${!#}" == /etc/os-release ]]; then
    set -- "${@:1:$#-1}" "$PWD/os-release"
fi
exec /usr/bin/grep "$@"
''')

    @unittest.skipIf(os.geteuid() == 0, 'Omarchy setup requires a desktop user')
    def test_omarchy_uses_builtin_setup_and_prints_relogin_notice(self):
        self.set_distro('"omarchy"')
        self.command('omarchy', '''
[[ "$#" == 3 && "$*" == "setup security ssh-agent" ]] || exit 98
echo 'Log out and back in to make the SSH agent available everywhere.'
''')
        notice = 'Log out and back in to make the SSH agent available everywhere.\n'
        result = self.bash('ssh.sh', 'main')
        self.assertEqual(result.stdout, notice)
        result = self.bash('ssh.sh', 'main --key missing --print-env')
        self.assertEqual(result.stdout, '')
        self.assertEqual(result.stderr, notice)
        self.assertFalse(self.state.exists())

    @unittest.skipIf(os.geteuid() == 0, 'Omarchy setup requires a desktop user')
    def test_omarchy_setup_failure_propagates(self):
        self.set_distro('omarchy')
        self.command('omarchy', 'echo "socket activation failed" >&2\nexit 7\n')
        result = self.bash('ssh.sh', 'main', expected=7)
        self.assertEqual(result.stdout, '')
        self.assertEqual(result.stderr, 'socket activation failed\n')
        self.assertFalse(self.state.exists())

    def test_fedora_loads_requested_key_and_prints_shell_exports(self):
        self.set_distro('fedora')
        self.command('omarchy', 'touch "$HOME/../forbidden-calls"\nexit 99\n')
        self.saved_state()
        key = self.ssh / 'work key'
        key.touch()
        result = self.bash('ssh.sh', '''
ssh-keygen() {
    [[ "$1" == -lf && "$2" == "$HOME/.ssh/work key" ]] || return 98
    echo '256 SHA256:work mock'
}
ssh-add() {
    if [[ "$1" == -l ]]; then return 1; fi
    [[ "$1" == "$HOME/.ssh/work key" ]] || return 98
    touch "$HOME/key-loaded"
}
main --key 'work key' --print-env
''')
        self.assertEqual(result.stdout, f'export SSH_AUTH_SOCK={self.sock_path} SSH_AGENT_PID=123\n')
        self.assertTrue((self.home / 'key-loaded').exists())

    def test_saved_agent_accepts_loaded_or_empty_but_rejects_unreachable(self):
        self.saved_state()
        for status in (0, 1, 2):
            with self.subTest(status=status):
                self.bash('ssh.sh', '''
mock_status="$1"
ssh-add() { return "$mock_status"; }
if load_saved_agent; then
    [[ "$mock_status" != 2 && "$SSH_AUTH_SOCK" == "$2" && "$SSH_AGENT_PID" == 123 ]]
else
    [[ "$mock_status" == 2 ]]
fi
''', status, self.sock_path)

    def test_unsafe_permissions_or_owner_reject_state_before_agent_contact(self):
        for mode, wrong_owner in ((0o644, False), (0o666, False), (0o600, True)):
            with self.subTest(mode=mode, wrong_owner=wrong_owner):
                self.saved_state(mode)
                self.bash('ssh.sh', '''
if [[ "$1" == True ]]; then
    stat() {
        if [[ "$2" == '%u' ]]; then echo "$(( $(id -u) + 1 ))"
        else command stat "$@"; fi
    }
fi
if load_saved_agent; then exit 98; fi
''', wrong_owner)

    def test_state_contents_are_data_and_never_evaluated(self):
        self.state.write_text('SSH_AUTH_SOCK=$(touch "$HOME/executed")\n'
                              'SSH_AGENT_PID=123; touch "$HOME/executed"\n'
                              'UNKNOWN=$(touch "$HOME/executed")\n')
        self.state.chmod(0o600)
        self.bash('ssh.sh', 'if load_saved_agent; then exit 98; fi')
        self.assertFalse((self.home / 'executed').exists())

    def test_stale_saved_socket_starts_mock_agent_and_saves_private_state(self):
        self.state.write_text('SSH_AUTH_SOCK=/nonexistent/stale.sock\nSSH_AGENT_PID=1\n')
        self.state.chmod(0o600)
        self.bash('ssh.sh', '''
mock_socket="$1"
ssh-agent() {
    printf 'SSH_AUTH_SOCK=%s; export SSH_AUTH_SOCK;\nSSH_AGENT_PID=456; export SSH_AGENT_PID;\n' "$mock_socket"
}
ensure_agent
[[ "$SSH_AUTH_SOCK" == "$mock_socket" && "$SSH_AGENT_PID" == 456 ]]
''', self.sock_path)
        self.assertEqual(self.state.stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.state.read_text(), f'SSH_AUTH_SOCK={self.sock_path}\nSSH_AGENT_PID=456\n')
        self.assertEqual(list(self.ssh.glob('.agent.env.tmp.*')), [])

    def test_failed_state_replacement_preserves_previous_and_cleans_temporary(self):
        self.saved_state()
        before = self.state.read_bytes()
        self.bash('ssh.sh', '''
SSH_AUTH_SOCK="$1"; SSH_AGENT_PID=456
trap cleanup_agent_tmp EXIT
mv() { return 7; }
save_agent
''', self.sock_path, expected=7)
        self.assertEqual(self.state.read_bytes(), before)
        self.assertEqual(list(self.ssh.glob('.agent.env.tmp.*')), [])

    def test_print_env_round_trips_literal_values_without_stdout_diagnostics(self):
        result = self.bash('ssh.sh', r'''
PRINT_ENV=1
SSH_AUTH_SOCK='some path/$(touch nope);socket'
SSH_AGENT_PID=123
log 'diagnostic'
print_agent_environment
''')
        self.assertEqual(result.stderr, 'diagnostic\n')
        restored = self.bash('ssh.sh', '''
eval "$1"
printf '%s' "$SSH_AUTH_SOCK"
''', result.stdout)
        self.assertEqual(restored.stdout, 'some path/$(touch nope);socket')
        self.assertFalse((self.work / 'nope').exists())
