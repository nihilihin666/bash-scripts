"""Exercise maintenance with isolated paths and fake system commands."""
import fcntl
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile
import time
import unittest

SCRIPT = Path(__file__).resolve().parents[1] / "os/maintenance.sh"


class MaintenanceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.home = Path(self.temp.name)
        self.bin = self.home / "bin"
        self.bin.mkdir()
        self.env = {
            **os.environ,
            "HOME": str(self.home),
            "PATH": f"{self.bin}:/usr/bin:/bin",
            "XDG_DATA_HOME": str(self.home / "data"),
            "XDG_DATA_DIRS": str(self.home / "system-data"),
        }

    def mock(self, name, body):
        path = self.bin / name
        path.write_text("#!/usr/bin/env bash\n" + body)
        path.chmod(0o755)
        return path

    def bash(self, code, *args, expected=0, **env):
        result = subprocess.run(
            ["bash", "-c", 'source "$1"; shift\n' + code, "test", str(SCRIPT), *args],
            env={**self.env, **env},
            text=True,
            capture_output=True,
            timeout=15,
        )
        self.assertEqual(result.returncode, expected, result.stdout + result.stderr)
        return result

    def test_apply_all_is_equivalent_to_explicit_options(self):
        code = 'parse_args "$@" && printf "%s\\n" "$apply $include_t3 $include_docker $dry_run $yes"'
        self.assertEqual(self.bash(code, "--apply-all", "--yes").stdout, "1 1 1 0 1\n")
        self.assertEqual(
            self.bash(code, "--apply", "--t3-releases", "--docker-build-cache", "--yes").stdout,
            "1 1 1 0 1\n",
        )
        self.bash('parse_args "$@"', "--yes", expected=2)
        self.bash('parse_args "$@"', "--unknown", expected=2)

    def test_dry_run_never_executes_cleanup(self):
        code = """
filesystem_key() { printf 'key\\n'; }
disk_report() { :; }
show_large_directories() { :; }
health_report() { :; }
firewall_report() { :; }
collect_cleanup() { printf '%s\\n' "$apply $include_t3 $include_docker"; npm_cache=/candidate; }
run_cleanup() { exit 83; }
run_system_tasks() { [[ "$*" == "0 " ]] || exit 84; }
main "$@"
"""
        for args, selected in (((), "0 0 0"),
                               (("--apply-all", "--yes", "--dry-run", "--firewall-details"), "1 1 1")):
            with self.subTest(args=args):
                result = self.bash(code, *args)
                self.assertIn(selected, result.stdout)
                self.assertIn("Report only.", result.stdout)
                if args:
                    self.assertIn("detailed firewall rules would use sudo", result.stdout)

    def test_disk_threshold_and_shared_btrfs_pool(self):
        mounts = [
            {"target": "/", "source": "/dev/sda3[/root]", "fstype": "btrfs", "maj:min": "0:1", "uuid": "shared"},
            {"target": "/home", "source": "/dev/sda3[/home]", "fstype": "btrfs", "maj:min": "0:2", "uuid": "shared"},
            {"target": "/media", "source": "/dev/sdb1", "fstype": "ext4", "maj:min": "8:17", "uuid": "other"},
            {"target": "/tmp", "source": "tmpfs", "fstype": "tmpfs", "maj:min": "0:3", "uuid": None},
        ]
        self.mock("findmnt", "cat <<'EOF'\n" + json.dumps({"filesystems": mounts}) + "\nEOF\n")
        setup = self.home / "sitecustomize.py"
        setup.write_text("""
import os
from types import SimpleNamespace
def statvfs(path):
    available = {"/": 11, "/home": 9, "/media": 10}[path]
    return SimpleNamespace(f_blocks=100, f_bavail=available, f_frsize=2**30)
os.statvfs = statvfs
""")
        result = self.bash("disk_report", PYTHONPATH=str(self.home))
        self.assertIn("WARNING '/', '/home': 9.0 GiB available (9.0%)", result.stdout)
        self.assertIn("OK '/media': 10.0 GiB available (10.0%)", result.stdout)
        self.assertNotIn("/tmp", result.stdout)

    def test_update_age_ignores_recent_installs_and_failed_upgrades(self):
        dnf = self.mock("dnf5", "printf '%s\\n' \"$HISTORY\"\n")
        now = int(time.time())
        recent = [
            {"status": "Ok", "command_line": "dnf install editor",
             "actions": ["Install", "Upgrade"], "end_time": now - 60},
            {"status": "Error", "actions": ["Upgrade"], "end_time": now - 120},
        ]
        for age, expected in ((71, "OK"), (73, "WARNING")):
            with self.subTest(age=age):
                records = recent + [
                    {"status": "Ok", "actions": ["Upgrade"], "end_time": now - age * 3600},
                ]
                result = self.bash(
                    'dnf="$1"; dnf_state="$HOME"; fedora_update_age', str(dnf),
                    HISTORY=json.dumps(records),
                )
                self.assertIn(f"{expected} last Fedora package upgrade", result.stdout)

    def test_omarchy_history_uses_only_completed_full_upgrades(self):
        logfile = self.home / "custom pacman.log"
        logfile.write_text(
            "[2020-01-01T10:00:00+0100] [PACMAN] starting full system upgrade\n"
            "[2020-01-01T10:00:01+0100] [ALPM] transaction started\n"
            "[2020-01-01T10:01:00+0100] [ALPM] transaction completed\n"
            "[2020-01-02T10:00:00+0100] [PACMAN] starting full system upgrade\n"
            "[2020-01-02T10:00:01+0100] [ALPM] transaction started\n"
            "[2020-01-03T10:00:00+0100] [PACMAN] Running 'pacman -S editor'\n"
            "[2020-01-03T10:00:01+0100] [ALPM] transaction started\n"
            "[2020-01-03T10:00:02+0100] [ALPM] transaction completed\n"
            "[2020-01-04T10:00:00+0100] [PACMAN] starting full system upgrade\n"
        )
        self.mock("pacman-conf", '[[ "$*" == LogFile ]] && printf "%s\\n" "$LOGFILE"')
        result = self.bash("omarchy_update_age", LOGFILE=str(logfile))
        self.assertIn("WARNING last completed Omarchy package upgrade: 2020-01-01", result.stdout)
        logfile.write_text("[2020-01-04T10:00:00+0100] [PACMAN] starting full system upgrade\n")
        self.bash("omarchy_update_age", LOGFILE=str(logfile), expected=1)

    def test_omarchy_ufw_report_and_report_only_pacman_caches(self):
        self.mock("systemctl", '[[ "$*" == "is-active ufw.service" ]] && echo active')
        self.mock("pacman-conf", '[[ "$*" == CacheDir ]] && printf "%s\\n" "/cache one" /other/cache')
        self.mock("sudo", 'printf "%s\\n" "$*"')
        result = self.bash("""
distro=omarchy
include_t3=0 include_docker=0 yes=1
have() { [[ "$1" == ufw || "$1" == sudo ]]; }
on_system_drive() { [[ "$1" == '/cache one' ]]; }
show_size() { printf '%s\\n' "$1"; }
firewall_report
collect_cleanup
[[ -z "$package_cache" ]] || exit 99
run_system_tasks 1 "$package_cache"
""")
        self.assertIn("UFW service: active", result.stdout)
        self.assertIn("Pacman cache /cache one (on the system drive, report only)", result.stdout)
        self.assertIn("Pacman cache /other/cache (outside the system drive or unverified, report only)", result.stdout)
        self.assertIn("-n -- /usr/bin/timeout 15s /usr/bin/ufw status verbose", result.stdout)

    def test_older_dnf_text_history_checks_status_and_package_actions(self):
        dnf = self.mock("dnf5", """
case "$*" in
    *'list --json') exit 1 ;;
    *'history list') printf ' ID Command line\\n 2 recent install\\n 1 old upgrade\\n' ;;
    *'history info 2 1') cat <<'EOF'
Transaction ID : 2
End time       : 2026-01-03 15:00:00
Status         : Ok
Packages altered:
  Install something
Transaction ID : 1
End time       : 2026-01-01 15:00:00
Status         : Ok
Packages altered:
  Upgrade something
EOF
    ;;
esac
""")
        result = self.bash('dnf="$1"; dnf_state="$HOME"; fedora_update_age', str(dnf), TZ="UTC")
        self.assertIn("last Fedora package upgrade: 2026-01-01T15:00:00", result.stdout)

    def test_symlink_and_nested_mount_are_ineligible_cache_targets(self):
        actual = self.home / "real cache"
        actual.mkdir()
        link = self.home / "link"
        link.symlink_to(actual, target_is_directory=True)
        self.mock("findmnt", "printf '%s\\n' \"$MOUNTS\"\n")
        escaped = str(actual).replace(" ", r"\x20")
        self.bash(
            'on_system_drive() { :; }; user_cache_target "$1" && ! user_cache_target "$2"',
            str(actual), str(link), MOUNTS="/",
        )
        self.bash(
            'on_system_drive() { :; }; ! user_cache_target "$1"',
            str(actual), MOUNTS=f"/\n{escaped}/nested",
        )

    def test_docker_rejects_remote_context_and_unverified_builder(self):
        self.bash('! local_docker', DOCKER_HOST="ssh://remote")
        self.bash("""
local_docker() { :; }
docker_local() { printf 'Driver: docker-container\\nEndpoint: default\\n'; }
! docker_cache_eligible
""")
        code = """
local_docker() { :; }
docker_local() {
    if [[ "$1" == buildx ]]; then printf 'Driver: docker\\nEndpoint: default\\n'
    else printf '/var/lib/docker|overlay2\\n'
    fi
}
on_system_drive() { [[ "$1" == "$DOCKER_SYSTEM_PATH" ]]; }
docker_cache_eligible
"""
        self.bash(code, DOCKER_SYSTEM_PATH="/var/lib/docker")
        self.bash(code, DOCKER_SYSTEM_PATH="/somewhere-else", expected=1)

    def test_firewall_reports_running_even_when_zones_are_unavailable(self):
        self.mock("firewall-cmd", """
if [[ "$1" == --state ]]; then
    printf 'running\\n'
else
    exit 1
fi
""")
        result = self.bash("""
have() { [[ "$1" == firewall-cmd ]]; }
local_docker() { return 1; }
firewall_report
printf 'done\\n'
""")
        self.assertIn("firewalld: running", result.stdout)
        self.assertIn("Active firewalld zones: unavailable", result.stdout)

    def test_firewall_reports_service_state_if_firewall_query_fails(self):
        self.mock("firewall-cmd", "exit 1\n")
        self.mock("systemctl", '[[ "$*" == "is-active --quiet firewalld.service" ]]\n')
        result = self.bash("""
have() { [[ "$1" == firewall-cmd || "$1" == systemctl ]]; }
local_docker() { return 1; }
firewall_report
""")
        self.assertIn("firewalld service: active (firewall query unavailable)", result.stdout)

    def test_firewall_report_only_queries_state_and_active_zones(self):
        self.mock("firewall-cmd", """
printf '%s\\n' "$*" >> "$HOME/firewall-calls"
case "$1" in
    --state) printf 'running\\n' ;;
    --get-active-zones) printf 'public\\n  interfaces: eth0\\ndocker\\n' ;;
    *) exit 88 ;;
esac
""")
        result = self.bash("""
have() { [[ "$1" == firewall-cmd ]]; }
local_docker() { return 1; }
firewall_report
""")
        self.assertIn("interfaces: eth0", result.stdout)
        self.assertEqual((self.home / "firewall-calls").read_text().splitlines(),
                         ["--state", "--get-active-zones"])

    def test_system_tasks_batch_details_and_cleanup_in_one_sudo(self):
        result = self.bash("""
yes=1
have() { :; }
system_package_target() { [[ "$1" == /var/cache/libdnf5 ]]; }
sudo() {
    [[ $# == 8 && "$1" == -n && "$2" == -- && "$3" == /usr/bin/bash &&
       "$4" == -p && "$5" == -c && "$8" == 1 ]] || return 78
    [[ "$6" == *'firewall-cmd --list-all-zones'* &&
       "$6" == *'--setopt=system_cachedir=/var/cache/libdnf5 clean packages'* ]] || return 79
    printf 'sudo call\\n'
}
run_system_tasks 1 /var/cache/libdnf5
""")
        self.assertEqual(result.stdout, "sudo call\n")

    def test_standalone_fedora_cleanup_rechecks_staged_updates_inside_sudo(self):
        result = self.bash("""
yes=1
have() { :; }
system_package_target() { [[ "$1" == /var/cache/libdnf5 ]]; }
sudo() {
    [[ $# == 8 && "$3" == /usr/bin/bash && "$8" == 0 &&
       "$6" == *'/system-update'* &&
       "$6" == *'--setopt=system_cachedir=/var/cache/libdnf5 clean packages'* ]] || return 79
    printf 'sudo call\\n'
}
run_system_tasks 0 /var/cache/libdnf5
""")
        self.assertEqual(result.stdout, "sudo call\n")

    def test_firewall_details_without_terminal_uses_noninteractive_sudo(self):
        result = self.bash("""
yes=0
have() { :; }
sudo() { printf '%s\\n' "$*"; }
run_system_tasks 1 ''
""")
        self.assertIn("-n -- /usr/bin/timeout 15s /usr/bin/firewall-cmd --list-all-zones", result.stdout)

    def test_npm_and_go_require_known_cache_layout(self):
        npm = self.home / "npm"
        cacache = npm / "_cacache"
        (cacache / "content-v2").mkdir(parents=True)
        go = self.home / "go"
        go.mkdir()
        sentinel = go / "README"
        sentinel.write_text("This directory holds cached build artifacts from the Go build system.\n")
        code = 'cache_on_system_drive() { :; }; npm_cache_target "$1" && go_cache_target "$2"'
        self.bash(code, str(npm), str(go))
        (cacache / "personal-files").mkdir()
        self.bash(code, str(npm), str(go), expected=1)
        (cacache / "personal-files").rmdir()
        shard = go / "ab"
        shard.mkdir()
        entry = shard / ("ab" * 32 + "-a")
        entry.touch()
        executable = shard / ("ab" * 32 + "-d") / "cached-tool"
        executable.parent.mkdir()
        executable.touch(mode=0o755)
        self.bash(code, str(npm), str(go))
        unrelated = executable.parent / "notes.txt"
        unrelated.touch()
        self.bash(code, str(npm), str(go), expected=1)
        unrelated.unlink()
        (shard / "unrelated").mkdir()
        self.bash(code, str(npm), str(go), expected=1)
        (shard / "unrelated").rmdir()
        sentinel.unlink()
        self.bash(code, str(npm), str(go), expected=1)

    def test_go_cleanup_ignores_flags_from_environment_and_goenv(self):
        self.mock("go", """
[[ "$*" == "clean -cache" && "$GOFLAGS" == "" && "$GOENV" == off &&
   "$GOWORK" == off && "$GOCACHE" == "$HOME/target" ]]
""")
        config = self.home / "go-env"
        config.write_text("GOFLAGS=-modcache\n")
        result = self.bash("""
npm_cache='' go_cache="$HOME/target" package_cache='' t3_targets='' docker_ready=0 yes=1
go_cache_target() { :; }
run_cleanup
""", GOFLAGS="-modcache -fuzzcache", GOENV=str(config), GOWORK=str(self.home / "go.work"))
        self.assertIn("Cleaned Go build cache", result.stdout)

    def test_cleanup_continues_after_one_action_fails(self):
        result = self.bash("""
npm_cache="$HOME/.npm" go_cache="$HOME/go" package_cache=/var/cache/libdnf5
t3_targets='' docker_ready=1 yes=1 dnf=/usr/bin/dnf5
npm_cache_target() { :; }
go_cache_target() { :; }
system_package_target() { :; }
npm_command() { return 1; }
go_command() { printf 'go args: %s\\n' "$*"; }
docker_cache_eligible() { :; }
docker() { printf 'docker args: %s\\n' "$*"; }
sudo() { printf 'sudo args: %s\\n' "$*"; return 1; }
have() { :; }
run_cleanup
""", expected=1)
        self.assertIn("npm package cache cleanup failed", result.stderr)
        self.assertIn("go args: clean -cache", result.stdout)
        self.assertIn("sudo args: -n -- /usr/bin/bash -p -c", result.stdout)
        self.assertIn("docker args: --context default buildx prune --builder default --filter until=168h --force",
                      result.stdout)

    def t3_setup(self):
        install = self.home / ".local/opt/t3code"
        releases = install / "releases"
        releases.mkdir(parents=True)
        data = b"mock AppImage"
        (install / "T3-Code.AppImage").write_bytes(data)
        active = hashlib.sha256(data).hexdigest()
        names = {role: value * 64 for role, value in
                 (("rollback", "b"), ("stale", "c"), ("process", "d"), ("desktop", "e"), ("mounted", "f"))}
        names["active"] = active
        for index, name in enumerate(names.values(), start=1):
            release = releases / name
            release.mkdir()
            (release / "AppRun").touch(mode=0o755)
            mtime = 100 if name == names["rollback"] else index
            os.utime(release, (mtime, mtime))
        (install / "current").symlink_to(releases / active)
        (install / "launcher.lock").touch()
        desktop = Path(self.env["XDG_DATA_HOME"]) / "applications"
        desktop.mkdir(parents=True)
        (desktop / "test.desktop").write_text(f"[Desktop Entry]\nExec={releases / names['desktop']}/AppRun\n")
        self.mock("lsof", f"printf '%s\\n' '{releases / names['process']}/AppRun'\n")
        output = json.dumps({"filesystems": [{"target": str(releases / names["mounted"] / "nested")}]})
        self.mock("findmnt", f"cat <<'EOF'\n{output}\nEOF\n")
        return install, releases, names

    def test_t3_prunes_only_stale_unreferenced_releases(self):
        install, releases, names = self.t3_setup()
        plan = self.bash("t3_releases plan").stdout.strip()
        self.assertEqual(plan, names["stale"])
        self.bash('t3_releases apply "$1"', plan)
        self.assertFalse((releases / names["stale"]).exists())
        self.assertEqual({entry.name for entry in releases.iterdir()}, set(names.values()) - {plan})
        self.assertEqual((install / "current").resolve(), releases / names["active"])

    def test_t3_busy_or_changed_selection_leaves_every_release(self):
        install, releases, names = self.t3_setup()
        plan = self.bash("t3_releases plan").stdout.strip()
        with (install / "launcher.lock").open("rb") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            self.bash('t3_releases apply "$1"', plan, expected=1)
        current = install / "current"
        current.unlink()
        current.symlink_to(releases / names["stale"])
        result = self.bash('t3_releases apply "$1"', plan, expected=1)
        self.assertIn("inventory or usage changed", result.stderr)
        self.assertEqual({entry.name for entry in releases.iterdir()}, set(names.values()))

    def test_t3_preserves_release_pinned_by_command_shortcut(self):
        _, releases, names = self.t3_setup()
        shortcut = self.home / ".local/bin/t3code"
        shortcut.parent.mkdir()
        shortcut.symlink_to(releases / names["stale"] / "AppRun")
        self.assertEqual(self.bash("t3_releases plan").stdout.strip(), "")

    def test_t3_skips_cleanup_when_installed_launcher_is_open(self):
        install, _, _ = self.t3_setup()
        self.mock("lsof", f"printf '%s\\n' '{install / 'launcher.sh'}'\n")
        result = self.bash("t3_releases plan", expected=1)
        self.assertIn("launcher is still open", result.stderr)


if __name__ == "__main__":
    unittest.main()
