"""Jujutsu installation with mocked package commands and isolated user state."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest


SCRIPT = Path(__file__).resolve().parents[1] / "fedora-setup-03-dev.sh"
MOCKS = r'''
command() {
  if [[ "$*" == '-v jj' ]]; then
    [[ "${JJ_INSTALLED:-0}" == 1 ]]
  else
    builtin command "$@"
  fi
}
is_pkg_available() { [[ "${PKG_AVAILABLE:-0}" == 1 ]]; }
ensure_pkg() {
  printf 'package: %s\n' "$*"
  if [[ "$1" == jj-cli ]]; then
    [[ "${INSTALL_FAIL:-0}" == 0 ]] || return 42
    JJ_INSTALLED="${PROVIDES_JJ:-1}"
  fi
}
dnf() {
  if [[ "$1" == --version ]]; then
    printf '%s\n' "${DNF_VERSION:-dnf5 version 5.2.0}"
  else
    printf 'dnf: %s\n' "$*"
    [[ "${COPR_FAIL:-0}" == 0 ]] || return 43
  fi
}
'''


class JujutsuTests(unittest.TestCase):
    def shell(self, code):
        with tempfile.TemporaryDirectory() as tmp:
            env = os.environ.copy()
            env.update(HOME=tmp, XDG_CONFIG_HOME=str(Path(tmp) / "config"))
            return subprocess.run(
                ["bash", "-c", 'source "$1"\n' + MOCKS + code, "test", str(SCRIPT)],
                text=True, capture_output=True, env=env, cwd=tmp,
            )

    def test_existing_command_does_not_change_packages_or_repositories(self):
        result = self.shell("JJ_INSTALLED=1\ninstall_jujutsu")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("already installed", result.stdout)
        self.assertNotIn("package:", result.stdout)
        self.assertNotIn("dnf:", result.stdout)

    def test_enabled_repository_does_not_enable_copr(self):
        result = self.shell("PKG_AVAILABLE=1\ninstall_jujutsu")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("package: jj-cli", result.stdout)
        self.assertNotIn("dnf:", result.stdout)
        self.assertNotIn("plugins", result.stdout)

    def test_copr_installation_supports_both_dnf_versions_and_reruns(self):
        for version, plugin in (("dnf5 version 5.2.0", "dnf5-plugins"),
                                ("4.21.1", "dnf-plugins-core")):
            with self.subTest(version=version):
                result = self.shell(
                    f'DNF_VERSION="{version}"\ninstall_jujutsu\ninstall_jujutsu'
                )
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stdout.count(f"package: {plugin}\n"), 1)
                self.assertEqual(result.stdout.count("dnf: copr enable -y aldantanneo/jj-vcs"), 1)
                self.assertEqual(result.stdout.count("package: jj-cli"), 1)
                self.assertLess(result.stdout.index(f"package: {plugin}"),
                                result.stdout.index("dnf: copr"))
                self.assertLess(result.stdout.index("dnf: copr"),
                                result.stdout.index("package: jj-cli"))

    def test_copr_failure_stops_before_package_installation(self):
        result = self.shell("COPR_FAIL=1\ninstall_jujutsu\necho continued")
        self.assertEqual(result.returncode, 43, result.stderr)
        self.assertNotIn("package: jj-cli", result.stdout)
        self.assertNotIn("continued", result.stdout)

    def test_package_failure_stops_setup(self):
        result = self.shell("PKG_AVAILABLE=1\nINSTALL_FAIL=1\ninstall_jujutsu\necho continued")
        self.assertEqual(result.returncode, 42, result.stderr)
        self.assertNotIn("continued", result.stdout)

    def test_missing_command_after_installation_is_an_error(self):
        result = self.shell("PKG_AVAILABLE=1\nPROVIDES_JJ=0\ninstall_jujutsu")
        self.assertEqual(result.returncode, 1)
        self.assertIn("did not provide the jj command", result.stderr)

    def test_main_installs_jujutsu_after_core_tools(self):
        result = self.shell(r'''
require_fedora() { :; }
resolve_execution_context() { :; }
acquire_lock() { :; }
install_core_tools() { echo core; }
install_jujutsu() { echo jujutsu; }
install_docker() { echo docker; }
install_go() { :; }
install_php_stack() { :; }
install_helpers() { :; }
install_gui_tools() { :; }
install_git_helpers() { :; }
install_github_cli() { :; }
print_summary() { :; }
main
''')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.splitlines(), ["core", "jujutsu", "docker"])

    def test_help_and_dry_run_do_not_install_anything(self):
        for option in ("--help", "-h", "--dry-run"):
            with self.subTest(option=option):
                result = self.shell(r'''
require_fedora() { :; }
resolve_execution_context() { ORIGINAL_USER=test; ORIGINAL_HOME="$HOME"; }
acquire_lock() { echo unexpected-lock; return 99; }
install_jujutsu() { echo unexpected-install; return 99; }
main ''' + option)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn("Jujutsu", result.stdout)
                for unexpected in ("unexpected-", "package:", "dnf:"):
                    self.assertNotIn(unexpected, result.stdout)


if __name__ == "__main__":
    unittest.main()
