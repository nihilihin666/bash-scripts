"""Run the KDE setup against a private command path, fake session and temporary XDG tree."""
import fcntl
import json
import os
from pathlib import Path
import pty
import shutil
import stat
import subprocess
import tempfile
import unittest

SCRIPT = Path(__file__).resolve().parents[1] / "fedora-setup-02-kde-settings.sh"
NAME = "kded_device_automounterrc"
KEYS = ("AutomountOnLogin", "AutomountOnPlugin", "AutomountUnknownDevices", "AutomountEnabled")
ALL = "[General]\n" + "".join(k + "=true\n" for k in KEYS)
HISTORY = "\n[Devices][one]\nEverMounted=true\n\n[Devices][two]\nForceAutomount=false\n"
PROMPT = "Automatically mount drives at login and when connected, including new USB devices? [Y/n]"
OLDER = "n\n30\nn\nn\nn\nn\n"
RICH = "y\ny\n15\ny\ny\n2\ny\ny\ny\ny\n"

# Exercise main, including real prompts, lock, backups and configuration ordering.
# Suppress only external desktop, host validation and installation operations.
SETUP = r'''
source "$1"
shift
require_fedora() { echo preflight >> events; }
resolve_execution_context() {
  USER_NAME=test USER_ID=$UID USER_HOME="$HOME" USER_RUNTIME_DIR="$XDG_RUNTIME_DIR"
  CONFIG_HOME="$XDG_CONFIG_HOME" STATE_HOME="$XDG_STATE_HOME" DATA_HOME="$XDG_DATA_HOME"
}
preflight_plasma_session() { :; }
xkb_layout_exists() { return 0; }
hungarian_locale_available() { return 0; }
rpm_installed() { [[ -f installed ]]; }
sudo() { echo "sudo $*" >> events; : > installed; }
dnf() { exit 91; }
check_desktop_integrations() { echo integrations >> events; }
discover_hot_corner_entries() { :; }
gdbus() { echo "$*" >> events; }
qtpaths() { :; }
plasma-apply-colorscheme() { kwriteconfig6 --file kdeglobals --group General --key ColorScheme -- "$1"; }
xdg-mime() {
  if [[ $1 == query ]]; then cat "mime-${3##*/}" 2>/dev/null || true
  else echo "$2" > "mime-${3##*/}"; echo "browser $2 $3" >> events; fi
}
window_settings_helper() {
  if [[ $1 == inspect ]]; then
    echo '{"desktops":[1,2],"panels":[{"id":42,"screen":0,"location":"bottom"}]}'
  else
    echo "window $3 $4" >> events
    [[ ! -e desktop-fail ]] || return 1
    echo "shortcuts desktops pager $3" > windows
    echo "applied"
  fi
}
main "$@"
'''

RPM = r'''#!/bin/bash
echo "rpm $*" >> auto
[[ "$*" == "-ql plasma-desktop" ]] || exit 92
echo "$HOME/lib/qt6/plugins/kf6/kded/device_automounter.so"
'''

BUS = r'''#!/bin/bash
echo "$*" >> auto
[[ $1 == --user && $2 == --auto-start=no && $3 == --allow-interactive-authorization=no &&
   $4 == --timeout=10s && $7 == org.kde.kded6 && $8 == /kded ]] || exit 93
fault=$(<fault)
if [[ $6 == introspect && $5 == --xml-interface ]]; then
  [[ $fault != unavailable ]] || exit 1
  echo '<node><interface name="org.kde.kded6">
    <method name="loadedModules"><arg direction="out" type="as"/></method>
    <method name="isModuleAutoloaded"><arg type="s"/><arg direction="out" type="b"/></method>'
  if [[ $fault != missing-setter ]]; then
    echo '<method name="setModuleAutoloading"><arg type="s"/><arg type="b"/></method>'
  fi
  echo '</interface></node>'
  exit 0
fi
[[ $5 == --json=short && $6 == call && $9 == org.kde.kded6 ]] || exit 94
case ${10} in
  loadedModules)
    if [[ $fault == bad-list ]]; then echo '{"type":"as","data":[[1]]}'
    elif [[ -e loaded ]]; then echo '{"type":"as","data":[["device_automounter"]]}'
    else echo '{"type":"as","data":[[]]}'; fi ;;
  isModuleAutoloaded)
    [[ ${11} == s && ${12} == device_automounter ]] || exit 95
    if [[ $fault == timeout ]]; then echo 'timed out' >&2; exit 1; fi
    if [[ $fault == malformed ]]; then echo '{"type":"b","data":["false"]}'; exit 0; fi
    if [[ -e setter && $fault == lost-bus ]]; then exit 1; fi
    echo "{\"type\":\"b\",\"data\":[$(<autoload)]}" ;;
  setModuleAutoloading)
    [[ ${11} == sb && ${12} == device_automounter ]] || exit 96
    : > setter
    echo "autoload ${13}" >> changes
    [[ $fault != ignored ]] || exit 0
    echo "${13}" > autoload
    [[ ${13} == true ]] || exit 0
    file="$XDG_CONFIG_HOME/kded_device_automounterrc"
    case $fault in
      setter-timeout) echo 'timed out' >&2; exit 1 ;;
      failed-restore|lost-bus) exit 1 ;;
      history) printf '\n[Devices][new]\nEverMounted=true\n' >> "$file"; exit 1 ;;
      replaced) echo '[General]' > replacement; mv replacement "$file"; exit 1 ;;
      conflict)
        content=$(<"$file"); echo "${content/AutomountEnabled=true/AutomountEnabled=0}" > "$file"; exit 1 ;;
      final) : > fail-read ;;
    esac ;;
  *) exit 97 ;;
esac
'''

CONFIG = r'''#!/bin/bash
tool=${0##*/}
file=$2 key=$6
if [[ ${file##*/} == kded_device_automounterrc || $key == Automount* ]]; then
  echo "$tool $*" >> auto
  fault=$(<fault)
  if [[ $tool == kreadconfig6 && -e fail-read ]]; then rm fail-read; exit 1; fi
  if [[ $tool == kwriteconfig6 ]]; then
    echo "$key ${!#}" >> changes
    if [[ $fault == failed-restore && $key == AutomountEnabled && ${!#} == --delete ]]; then exit 2; fi
  fi
else
  echo "$tool $*" >> events
fi
if [[ -x "$HOME/$tool" ]]; then "$HOME/$tool" "$@" || exit $?
else python3 "$HOME/config.py" "$tool" "$@" || exit $?; fi
if [[ $tool == kwriteconfig6 && ${file##*/} == kded_device_automounterrc && ${!#} == true ]]; then
  case $fault in
    "write-$key") exit 2 ;;
    "read-$key") : > fail-read ;;
    "INT-$key") kill -INT "$PPID" ;;
    "TERM-$key") kill -TERM "$SETUP_PID" ;;
  esac
fi
'''

# Minimal KConfig stand-in for test machines without KDE.
FALLBACK = r'''
import configparser, os, sys
from pathlib import Path
tool, _, name, _, group, _, key, *args = sys.argv[1:]
file = Path(os.environ["XDG_CONFIG_HOME"]) / name
config = configparser.ConfigParser(interpolation=None)
config.optionxform = str
if tool == "kreadconfig6":
    config.read([Path(os.environ["XDG_CONFIG_DIRS"]) / name, file])
    print(config.get(group, key, fallback=args[-1]))
else:
    config.read(file)
    if not config.has_section(group):
        config.add_section(group)
    if "--delete" in args:
        config.remove_option(group, key)
        if not config[group]:
            config.remove_section(group)
    else:
        config.set(group, key, args[-1])
    with file.open("w") as stream:
        config.write(stream, space_around_delimiters=False)
'''


class AutomountTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="setup $test ")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.bin = self.root / "bin"
        self.cfg = self.root / "config space"
        self.state = self.root / "state"
        self.system = self.root / "defaults"
        self.data = self.root / "data"
        self.target = self.cfg / NAME
        self.plugin = self.root / "lib/qt6/plugins/kf6/kded/device_automounter.so"
        self.plugin.parent.mkdir(parents=True)
        self.plugin.touch()
        for directory in (self.bin, self.cfg, self.state, self.system, self.data):
            directory.mkdir()
        self.env = dict(HOME=str(self.root), PATH=str(self.bin), XDG_CONFIG_HOME=str(self.cfg),
                        XDG_STATE_HOME=str(self.state), XDG_CONFIG_DIRS=str(self.system),
                        XDG_DATA_HOME=str(self.data), XDG_DATA_DIRS=str(self.data),
                        XDG_RUNTIME_DIR=str(self.root), DBUS_SESSION_BUS_ADDRESS="unix:path=/nonexistent",
                        DBUS_SYSTEM_BUS_ADDRESS="unix:path=/nonexistent", PYTHONDONTWRITEBYTECODE="1")
        for name in "bash basename cat chmod cp date flock mkdir mv python3 rm stat".split():
            (self.bin / name).symlink_to(shutil.which(name))
        for name in ("kreadconfig6", "kwriteconfig6"):
            if shutil.which(name):
                (self.root / name).symlink_to(shutil.which(name))
        (self.root / "config.py").write_text(FALLBACK)
        (self.root / "dbus.py").touch()
        for name, script in (("rpm", RPM), ("busctl", BUS), ("kwriteconfig6", CONFIG), ("kreadconfig6", CONFIG)):
            path = self.bin / name
            path.write_text(script)
            path.chmod(0o700)
        (self.root / "installed").touch()
        (self.root / "autoload").write_text("false")

    def read(self, name):
        return (self.root / name).read_text().strip()

    def shell(self, answers="", *, code=SETUP, args=(), status=0, tty=False):
        for log in ("auto", "events", "changes"):
            (self.root / log).write_text("")
        command = ["bash", "-c", 'export SETUP_PID=$$\n' + code, "test", str(SCRIPT), *args]
        options = dict(env=self.env, cwd=self.root, capture_output=True, text=True, timeout=20)
        if tty:
            master, slave = pty.openpty()
            try:
                os.write(master, (answers + "\x04").encode())
                result = subprocess.run(command, stdin=slave, **options)
            finally:
                os.close(master)
                os.close(slave)
        else:
            result = subprocess.run(command, input=answers, **options)
        self.assertEqual(result.returncode, status, result.stdout + result.stderr)
        self.assertNotIn("Unexpected failure", result.stderr)
        return result

    def setup(self, answer="y\n", *, fault="", earlier=OLDER, **kwargs):
        (self.root / "fault").write_text(fault)
        return self.shell(earlier + answer, **kwargs)

    def archives(self):
        return list(self.state.glob("fedora-setup/kde-backups/*/automount"))

    def optional(self):
        (self.root / "installed").unlink()
        for path in ("applications/firefox.desktop", "color-schemes/BreezeLight.colors",
                     "color-schemes/BreezeDark.colors"):
            file = self.data / path
            file.parent.mkdir(exist_ok=True)
            file.touch()
        (self.cfg / "kwinrc").write_text("[ElectricBorders]\nTopLeft=7\n")

    def test_choice_and_redirected_eof(self):
        code = SETUP.removesuffix('main "$@"\n') + '''
resolve_execution_context
ENABLE_AUTOMOUNT=1
collect_choices
echo "automount=$ENABLE_AUTOMOUNT lock=$LOCK_MINUTES"
'''
        for answer in ("y\n", "Y\n", "\n", "bad\ny\n", "n\n", "N\n", ""):
            with self.subTest(answer=answer):
                result = self.shell(OLDER + answer, code=code)
                expected = int(answer not in ("", "n\n", "N\n"))
                self.assertIn(f"automount={expected} lock=30", result.stdout)
                self.assertEqual(result.stdout.count("Enter y or n."), int(answer.startswith("bad")))
        self.assertIn("input ended", self.shell(OLDER[:-2], status=1).stderr)
        self.assertIn("input ended", self.shell(OLDER + "bad\n", status=1).stderr)
        self.assertFalse(any(self.state.iterdir()))

    def test_tty_single_prompt_default_and_cancellation(self):
        for answer, status in (("", 1), ("n\n", 0), ("\n", 0), ("invalid\nY\n", 0)):
            result = self.setup(answer, tty=True, status=status)
            self.assertEqual(result.stderr.count(PROMPT), 1 + int(answer.startswith("invalid")))
            self.assertLess(result.stderr.index("hot corner"), result.stderr.index(PROMPT))
            if status:
                self.assertIn("input ended", result.stderr)
                self.assertFalse(any(self.state.iterdir()))
            elif answer != "n\n":
                self.assertIn("configured", result.stdout)

    def test_arguments_and_dry_run(self):
        for args in (("-h",), ("--help",), ("--lock-minutes", "08", "--dry-run")):
            result = self.shell(args=args)
            self.assertIn("automount", result.stdout)
            self.assertNotIn(PROMPT, result.stderr)
            self.assertFalse(self.read("events") or self.read("auto"))
        for args in (("--automount",), ("--lock-minutes", "0")):
            self.shell(args=args, status=1)
        self.assertFalse(any(self.state.iterdir()))
        self.assertIn("after 8 minutes", self.setup(earlier="n\nn\nn\nn\nn\n", args=("--lock-minutes", "08")).stdout)

    def test_prompt_after_yakuake_decline_and_acceptance(self):
        self.optional()
        for answer in ("n\n", "y\n"):
            result = self.setup("n\n", earlier=RICH[:-2] + answer, tty=True)
            self.assertEqual(result.stderr.count(PROMPT), 1)
            self.assertLess(result.stderr.index("Install Yakuake"), result.stderr.index(PROMPT))
            self.assertFalse(self.read("auto"))

    def test_reruns_decline_and_repair(self):
        for answer in ("", "N\n"):
            self.assertIn("unchanged by choice", self.setup(answer).stdout)
            self.assertFalse(self.read("auto") or self.target.exists())
        self.assertIn("configured for next login", self.setup("\n").stdout)
        self.assertEqual(self.read("changes").splitlines(), [k + " true" for k in KEYS] + ["autoload true"])
        self.assertIn("already configured", self.setup().stdout)
        self.assertFalse(self.read("changes"))
        self.assertEqual(len(self.archives()), 1)
        self.target.write_text(ALL.replace("OnLogin=true", "OnLogin=false"))
        self.assertIn("unchanged by choice", self.setup("n\n").stdout)
        self.assertFalse(self.read("auto"))
        self.assertIn("OnLogin=false", self.target.read_text())
        self.setup()
        self.assertEqual(self.read("changes"), "AutomountOnLogin true")

    def test_states_and_private_backup(self):
        for loaded in (True, False):
            (self.root / "loaded").unlink(missing_ok=True)
            if loaded:
                (self.root / "loaded").touch()
            for autoload in ("true", "false"):
                (self.root / "autoload").write_text(autoload)
                self.target.write_text(ALL + HISTORY)
                before = set(self.archives())
                result = self.setup()
                self.assertIn("loadedModules", self.read("auto"))
                self.assertEqual(self.target.read_text(), ALL + HISTORY)
                if autoload == "true":
                    self.assertIn("already configured", result.stdout)
                    self.assertFalse(self.read("changes"))
                    self.assertEqual(before, set(self.archives()))
                else:
                    self.assertEqual(self.read("changes"), "autoload true")
                    archive, = set(self.archives()) - before
                    self.assertEqual((archive / NAME).read_text(), ALL + HISTORY)
                    meta = json.loads((archive / "before.json").read_text())
                    self.assertEqual(meta["loaded"], loaded)
                    self.assertFalse(meta["effective"]["device_automounter"])
                    self.assertEqual(meta["enable"], ["device_automounter"])
                    self.assertEqual(stat.S_IMODE(archive.stat().st_mode), 0o700)
                    for path in archive.iterdir():
                        self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
                    self.assertTrue((archive / "changes.log").read_text().endswith("complete\n"))

    def test_inheritance_explicit_false_and_history(self):
        (self.system / NAME).write_text("[General]\nAutomountOnLogin=true\nAutomountOnPlugin=false\n")
        original = "[General]\nExtra=keep\nAutomountUnknownDevices=OFF\nAutomountEnabled=true\n" + HISTORY
        self.target.write_text(original)
        self.assertIn("prior state restored", self.setup(fault="setter-timeout").stdout)
        archive, = self.archives()
        meta = json.loads((archive / "before.json").read_text())
        self.assertIsNone(meta["local"]["AutomountOnLogin"])
        self.assertEqual(meta["local"]["AutomountUnknownDevices"], "OFF")
        self.assertEqual((archive / NAME).read_text(), original)
        self.assertNotIn("AutomountOnPlugin", self.target.read_text())
        self.assertIn("AutomountUnknownDevices=OFF", self.target.read_text())
        (self.root / "autoload").write_text("true")
        self.setup()
        self.assertEqual(self.read("changes").splitlines(), [k + " true" for k in KEYS[1:3]])
        for line in ("Extra=keep", *HISTORY.strip().splitlines()):
            self.assertIn(line, self.target.read_text())
        self.assertNotIn("AutomountOnLogin", self.target.read_text())

    def test_preflight_and_unsafe_targets(self):
        for fault in ("unavailable", "timeout", "malformed", "bad-list", "missing-setter"):
            with self.subTest(fault=fault):
                self.assertIn("skipped:", self.setup(fault=fault).stdout)
                self.assertFalse(self.read("changes") or self.archives())
        for path in (self.plugin, self.bin / "busctl"):
            saved = path.rename(path.with_suffix(".missing"))
            self.assertIn("unavailable", self.setup().stdout)
            saved.rename(path)
        for data in ("[General][$i]\n", "[General]\nAutomountOnLogin[$i]=false\n",
                     "[General]\nAutomountOnPlugin=maybe\n", "[$i]\n"):
            self.target.write_text(data)
            self.assertIn("skipped:", self.setup().stdout)
            self.assertEqual(self.target.read_text(), data)
        self.target.unlink()
        (self.system / NAME).write_text("[General]\nAutomountEnabled[$i]=false\n")
        self.assertIn("skipped:", self.setup().stdout)
        (self.system / NAME).unlink()
        for make in (lambda: self.target.symlink_to(self.plugin), lambda: os.mkfifo(self.target),
                     lambda: os.link(self.plugin, self.target), self.target.mkdir):
            make()
            self.assertIn("unsafe", self.setup().stdout)
            self.target.rmdir() if self.target.is_dir() else self.target.unlink()
        self.assertFalse(self.archives())

    def test_backup_failure_and_lock(self):
        code = SETUP.replace("check_desktop_integrations() {", 'check_desktop_integrations() { mkdir "$BACKUP_DIR/automount";')
        self.assertIn("skipped:", self.setup(code=code).stdout)
        self.assertFalse(self.read("changes") or self.target.exists())
        with (self.root / "fedora-setup-02-kde-settings.lock").open("w") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            self.assertIn("already running", self.setup(status=1).stderr)
            self.assertFalse(self.read("auto"))

    def test_private_home_with_group_writable_subdirectories(self):
        self.cfg.chmod(0o775)
        self.state.chmod(0o775)
        self.assertIn("configured for next login", self.setup(code="umask 002\n" + SETUP).stdout)

    def test_wrong_owner_and_unsafe_parent(self):
        # Model a foreign uid without root or a chown on the test host.
        self.env["PYTHONPATH"] = str(self.root)
        (self.root / "sitecustomize.py").write_text("""
import os
from pathlib import Path
original = Path.lstat
def lstat(path):
    info = original(path)
    if path.name == "kded_device_automounterrc":
        fields = list(info)
        fields[4] += 1
        return os.stat_result(fields)
    return info
Path.lstat = lstat
""")
        self.target.write_text(ALL)
        self.assertIn("unsafe", self.setup().stdout)
        self.target.unlink()
        self.state.chmod(0o777)
        self.assertIn("unsafe directory", self.setup().stdout)
        self.assertFalse(self.read("changes") or self.archives())

    def test_failure_after_each_write_and_readback(self):
        for index, key in enumerate(KEYS):
            for fault in ("write-", "read-"):
                with self.subTest(key=key, fault=fault):
                    result = self.setup(fault=fault + key)
                    self.assertIn("prior state restored", result.stdout)
                    self.assertFalse(self.target.exists())
                    self.assertEqual(self.read("changes").splitlines(),
                                     [k + " true" for k in KEYS[:index+1]] +
                                     [k + " --delete" for k in reversed(KEYS[:index+1])])
                    self.assertEqual(self.read("autoload"), "false")

    def test_module_failures_and_final_verification(self):
        for fault in ("ignored", "setter-timeout", "final", "history"):
            self.target.write_text("")
            result = self.setup(fault=fault)
            self.assertIn("prior state restored", result.stdout)
            self.assertEqual(self.read("autoload"), "false")
            if fault == "history":
                self.assertIn("[Devices][new]", self.target.read_text())
            else:
                self.assertEqual(self.target.read_text(), "")
            if fault != "ignored":
                self.assertIn("autoload true\nautoload false\nAutomountEnabled --delete", self.read("changes"))

    def test_conflicts_and_unverifiable_recovery(self):
        for fault in ("lost-bus", "failed-restore", "replaced", "conflict"):
            self.target.unlink(missing_ok=True)
            (self.root / "setter").unlink(missing_ok=True)
            (self.root / "autoload").write_text("false")
            result = self.setup(fault=fault, status=1)
            self.assertIn("incomplete recovery", result.stdout)
            self.assertIn("KDE settings setup finished", result.stdout)
            self.assertIn("/automount", result.stderr)
            if fault == "replaced":
                self.assertEqual(self.target.read_text(), "[General]\n")
            else:
                self.assertIn("AutomountOnLogin --delete", self.read("changes"))
            if fault == "conflict":
                self.assertIn("AutomountEnabled=0", self.target.read_text())
            if fault == "failed-restore":
                self.assertIn("AutomountEnabled=true", self.target.read_text())

    def test_interrupts_restore_pending_changes(self):
        previous = set()
        for sig, status in (("INT", 130), ("TERM", 143)):
            result = self.setup(fault=sig + "-AutomountOnPlugin", status=status)
            self.assertIn("prior state restored", result.stderr)
            self.assertFalse(self.target.exists())
            self.assertIn("/automount", result.stderr)
            self.assertNotIn("Restoring KDE", result.stderr)
            self.assertTrue((self.cfg / "kxkbrc").exists())
            archive, = set(self.archives()) - previous
            previous.add(archive)
            self.assertFalse(json.loads((archive / "before.json").read_text())["existed"])
            self.assertEqual((archive / "changes.log").read_text().splitlines()[1:], [
                "pending AutomountOnLogin", "verified AutomountOnLogin", "pending AutomountOnPlugin",
                "recovered AutomountOnPlugin", "recovered AutomountOnLogin"])

    def test_full_desktop_order_and_isolation(self):
        self.optional()

        def desktop():
            return {p.name: p.read_bytes() for p in [*self.cfg.iterdir(), *self.root.glob("mime-*"),
                                                      self.root / "windows"] if p.name != NAME}
        baseline = None
        for answer, fault in (("", ""), ("n\n", ""), ("y\n", "setter-timeout"), ("y\n", "")):
            for path in [*self.cfg.iterdir(), *self.root.glob("mime-*"), self.root / "installed"]:
                path.unlink(missing_ok=True)
            (self.cfg / "kwinrc").write_text("[ElectricBorders]\nTopLeft=7\n")
            result = self.setup(answer, fault=fault, earlier=RICH)
            events = self.read("events")
            if baseline is None:
                baseline = desktop(), events
            self.assertEqual((desktop(), events), baseline)
            self.assertEqual(events.count("sudo dnf install -y yakuake"), 1)
            self.assertTrue(events.endswith("window 42 0"))
            self.assertNotIn("Restoring KDE", result.stderr)
            if answer != "y\n":
                self.assertFalse(self.read("auto"))
            elif fault:
                self.assertIn("prior state restored", result.stdout)
            else:
                self.assertIn("configured for next login", result.stdout)
        for setting in ("LayoutList=gb,hu", "NumLock=0", "LockOnResume=true", "Timeout=15",
                        "LANG=hu_HU.UTF-8", "loginMode=emptySession", "ColorScheme=BreezeLight",
                        "TopLeft=None", "shortcuts desktops pager 42", "firefox.desktop"):
            self.assertIn(setting, str(desktop()))
        (self.root / "desktop-fail").touch()
        self.setup(earlier=RICH[:-2], status=1)
        self.assertFalse(self.read("auto"))


if __name__ == "__main__":
    unittest.main()
