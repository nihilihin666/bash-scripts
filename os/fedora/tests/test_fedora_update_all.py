"""Run with python3 -m unittest discover -s os/fedora/tests -v.

All update commands and system preconditions are mocked; no real updates run.
"""

import datetime
import hashlib
import json
import shutil
import time
import os
from pathlib import Path
import subprocess
import shlex
import sys
import tempfile
import unittest


SCRIPT = Path(__file__).resolve().parents[1] / "fedora-update-all.sh"
DF_CALL = "df -B1 --output=size,avail -- /"

MOCKS = r'''
source "$1"
TRACE="$2"
SUDO_USER=""
require_fedora() { :; }
require_root_unless_dry_run() { :; }
acquire_lock() { printf 'lock\n' >> "$TRACE"; }
df() {
  printf 'df %s\n' "$*" >> "$TRACE"
  [[ "$LC_ALL" == C && "$*" == '-B1 --output=size,avail -- /' ]] || return 99
  printf '   1B-blocks       Avail\n%s\n' "${DF_ROW-200000000000   50000000000}"
  return "${DF_RC:-0}"
}
has_cmd() {
  case "$1" in
    fwupdmgr) [[ ${HAVE_FWUPD:-1} == 1 ]] ;;
    flatpak) [[ ${HAVE_FLATPAK:-1} == 1 ]] ;;
    snap) [[ ${HAVE_SNAP:-1} == 1 ]] ;;
    python3) [[ ${HAVE_PYTHON:-1} == 1 ]] ;;
    *) return 1 ;;
  esac
}
dnf() {
  printf 'dnf %s\n' "$*" >> "$TRACE"
  case "$*" in
    'upgrade --refresh'*) return "${DNF_RC:-0}" ;;
    'needs-restarting --help') return "${DNF_HELP_RC:-0}" ;;
    'needs-restarting --reboothint') return "${DNF_REBOOT_RC:-0}" ;;
    *) return 99 ;;
  esac
}
fwupdmgr() {
  printf 'fwupdmgr %s\n' "$*" >> "$TRACE"
  case "$1" in
    --help)
      if [[ ${FW_CHECK_SUPPORTED:-1} == 1 ]]; then
        printf '  check-reboot-needed [DEVICE-ID|GUID]\n'
      fi
      if [[ ${FW_JSON_SUPPORTED:-1} == 1 ]]; then
        printf '  --json Output in JSON format\n'
      fi
      return "${FW_HELP_RC:-0}" ;;
    refresh) return "${FW_REFRESH_RC:-0}" ;;
    get-updates)
      printf 'Devices with no available firmware updates:\n  Device A\n'
      printf 'Device B: firmware update available\n'
      return "${FW_QUERY_RC:-0}" ;;
    update)
      [[ "$*" == 'update --no-reboot-check' || "$*" == 'update --no-reboot-check --assume-yes' ]] || return 99
      printf 'Device-specific firmware instructions\n'
      return "${FW_UPDATE_RC:-0}" ;;
    get-devices)
      [[ "$*" == 'get-devices --json' ]] || return 99
      if [[ -n ${FW_DEVICES_JSON+x} ]]; then
        printf '%s\n' "$FW_DEVICES_JSON"
      elif [[ ${FW_REBOOT_RC:-2} == 0 ]]; then
        printf '%s\n' '{"Devices":[{"UpdateState":4,"Flags":["needs-reboot"]}]}'
      else
        printf '%s\n' '{"Devices":[]}'
      fi
      case "${FW_REBOOT_RC:-2}" in
        0|2) return 0 ;;
        *) return "$FW_REBOOT_RC" ;;
      esac ;;
    *) return 99 ;;
  esac
}
flatpak() {
  printf 'flatpak %s\n' "$*" >> "$TRACE"
  case "$2" in
    remotes)
      printf '%s' "${FLATPAK_REMOTES-flathub}"
      return "${FLATPAK_REMOTES_RC:-0}" ;;
    remote-ls)
      if [[ ${HIDDEN_FLATPAK_UPDATE:-0} == 1 && "$*" != *'--all'* ]]; then
        return 0
      fi
      if [[ ${FLATPAK_WARNING:-0} == 1 ]]; then
        printf 'Warning: example diagnostic\n' >&2
      fi
      printf '%s' "${FLATPAK_UPDATES-org.example.App}"
      return "${FLATPAK_QUERY_RC:-0}" ;;
    update) return "${FLATPAK_UPDATE_RC:-0}" ;;
    *) return 99 ;;
  esac
}
snap() {
  printf 'snap %s\n' "$*" >> "$TRACE"
  if [[ "$*" == 'refresh --list' ]]; then
    printf '%s\n' "${SNAP_UPDATES-example-snap}"
    return "${SNAP_QUERY_RC:-0}"
  fi
  [[ "$*" == refresh ]] || return 99
  return "${SNAP_UPDATE_RC:-0}"
}
'''


def isolated_env(home):
    tools = home / "bin"
    tools.mkdir()
    for name in ("awk", "bash", "cat", "cut", "env", "flock", "grep", "mkdir", "python3", "realpath",
                 "sleep", "stat", "timeout"):
        (tools / name).symlink_to(shutil.which(name))
    return dict(HOME=str(home), PATH=str(tools), LC_ALL="C.UTF-8",
                XDG_RUNTIME_DIR=str(home), XDG_DATA_HOME=str(home / "data"),
                XDG_CONFIG_HOME=str(home / "config"), XDG_CACHE_HOME=str(home / "cache"))


class FedoraUpdateTests(unittest.TestCase):
    def run_script(self, setup="", args="--yes", expected=0, answers="", stderr_contains=()):
        with tempfile.TemporaryDirectory() as directory:
            trace = Path(directory) / "trace"
            trace.touch()
            env = isolated_env(Path(directory))
            result = subprocess.run(
                ["bash", "-c", MOCKS + "\n" + setup + "\nmain " + args,
                 "test", str(SCRIPT), str(trace)],
                input=answers, capture_output=True, text=True, env=env, timeout=10,
            )
            calls = trace.read_text().splitlines()
        self.assertEqual(result.returncode, expected, result.stdout + result.stderr)
        for message in stderr_contains:
            self.assertIn(message, result.stderr)
        return result.stdout + result.stderr, calls

    def test_available_space_below_either_minimum_stops_updates(self):
        cases = (
            ("200000000000 18000000000", "18.00 GB (9.00%)", "the 10% minimum"),
            ("50000000000 9000000000", "9.00 GB (18.00%)", "the 10 GB minimum"),
            ("100000000000 9000000000", "9.00 GB (9.00%)", "both minimums (10% and 10 GB)"),
            ("100000000000 -4096", "0.00 GB (0.00%)", "both minimums (10% and 10 GB)"),
        )
        for row, available, missing in cases:
            with self.subTest(row=row):
                output, calls = self.run_script(
                    "DF_ROW=" + shlex.quote(row), expected=1,
                    stderr_contains=(f"[WARN] Update stopped: / has {available} available, below {missing}.",
                                     "Free space on / and rerun."))
                self.assertEqual(calls, ["lock", DF_CALL])
                self.assertNotIn("Update summary", output)

    def test_exact_available_space_thresholds_allow_updates(self):
        for row in ("200000000000 20000000000", "50000000000 10000000000",
                    "100000000000 10000000000", "100000000001 10000000001"):
            with self.subTest(row=row):
                _, calls = self.run_script("DF_ROW=" + shlex.quote(row))
                self.assertEqual(calls[:3], ["lock", DF_CALL, "dnf upgrade --refresh -y"])

    def test_available_space_one_byte_short_stops_updates(self):
        for row, missing in (("100000000001 10000000000", "the 10% minimum"),
                             ("50000000000 9999999999", "the 10 GB minimum")):
            with self.subTest(row=row):
                _, calls = self.run_script(
                    "DF_ROW=" + shlex.quote(row), expected=1,
                    stderr_contains=(f"below {missing}.",))
                self.assertEqual(calls, ["lock", DF_CALL])

    def test_unverifiable_available_space_stops_updates(self):
        setups = ["DF_RC=1"]
        for row in ("", "200000000000 unknown", "0 0", "200000000000 300000000000",
                    "18446744273709551616 50000000000", "200000000000 50000000000\n1 1"):
            setups.append("DF_ROW=" + shlex.quote(row))
        for setup in setups:
            with self.subTest(setup=setup):
                _, calls = self.run_script(
                    setup, expected=1,
                    stderr_contains=("[WARN] Update stopped: could not verify available space on /.",))
                self.assertEqual(calls, ["lock", DF_CALL])

    def test_mixed_firmware_output_still_installs(self):
        output, calls = self.run_script()
        self.assertIn("Devices with no available firmware updates:", output)
        self.assertIn("fwupdmgr update --no-reboot-check --assume-yes", calls)
        self.assertIn("Device-specific firmware instructions", output)
        self.assertIn("without detected failures", output)

    def test_firmware_nothing_to_do(self):
        output, calls = self.run_script("FW_QUERY_RC=2")
        self.assertNotIn("fwupdmgr update --no-reboot-check --assume-yes", calls)
        self.assertIn("No firmware updates available", output)
        self.assertIn("fwupdmgr get-devices --json", calls)

    def test_firmware_query_failure_is_not_hidden_by_output(self):
        for status in (1, 3):
            with self.subTest(status=status):
                output, calls = self.run_script(f"FW_QUERY_RC={status}", expected=1)
                self.assertNotIn("fwupdmgr update --no-reboot-check --assume-yes", calls)
                self.assertIn(f"Firmware update query (exit {status})", output)
                self.assertIn("1 failed operation(s)", output)

    def test_firmware_refresh_failure_still_queries_and_installs(self):
        output, calls = self.run_script("FW_REFRESH_RC=1", expected=1)
        self.assertIn("Firmware metadata refresh (exit 1)", output)
        self.assertIn("fwupdmgr update --no-reboot-check --assume-yes", calls)

    def test_firmware_noop_refresh_and_install_are_not_failures(self):
        output, _ = self.run_script("FW_REFRESH_RC=2\nFW_UPDATE_RC=2")
        self.assertIn("without detected failures", output)

    def test_update_order_and_reboot_prompt_suppression(self):
        _, calls = self.run_script()
        stages = ["dnf upgrade --refresh -y", "flatpak --system update -y",
                  "snap refresh", "fwupdmgr update --no-reboot-check --assume-yes",
                  "dnf needs-restarting --reboothint",
                  "fwupdmgr get-devices --json"]
        indices = [calls.index(stage) for stage in stages]
        self.assertEqual(indices, sorted(indices))

    def test_skip_reboot_check_preserves_updates_and_skips_both_checks(self):
        _, default_calls = self.run_script()
        output, calls = self.run_script(args="--yes --skip-reboot-check")
        self.assertEqual(default_calls[-4:], ["dnf needs-restarting --help",
                                             "dnf needs-restarting --reboothint",
                                             "fwupdmgr --help", "fwupdmgr get-devices --json"])
        self.assertEqual(calls, default_calls[:-4])
        summary = output.split("==> Update summary", 1)[1]
        self.assertIn("Package and firmware restart checks were skipped", summary)
        self.assertNotIn("No reboot or shutdown is currently recommended", summary)

    def test_partial_failures_continue_and_are_counted(self):
        output, calls = self.run_script(
            "FLATPAK_UPDATE_RC=1\nSNAP_UPDATE_RC=1\nFW_UPDATE_RC=1", expected=1)
        self.assertIn("3 failed operation(s)", output)
        for label in ("system Flatpak installation", "Snap installation", "Firmware installation"):
            self.assertIn(label, output)
        self.assertIn("fwupdmgr get-devices --json", calls)

    def test_discovery_failures_are_counted(self):
        for setting, label, skipped in (
            ("FLATPAK_REMOTES_RC=1", "system Flatpak remote query", "flatpak --system update -y"),
            ("FLATPAK_QUERY_RC=1", "system Flatpak update query", "flatpak --system update -y"),
            ("SNAP_QUERY_RC=1", "Snap update query", "snap refresh"),
        ):
            with self.subTest(setting=setting):
                output, calls = self.run_script(setting, expected=1)
                self.assertIn(label, output)
                self.assertIn("1 failed operation(s)", output)
                self.assertNotIn(skipped, calls)
                self.assertIn("fwupdmgr update --no-reboot-check --assume-yes", calls)

    def test_missing_optional_tools_are_not_failures(self):
        output, calls = self.run_script("HAVE_FLATPAK=0\nHAVE_SNAP=0\nHAVE_FWUPD=0")
        self.assertFalse(any(call.startswith(("flatpak ", "snap ", "fwupdmgr ")) for call in calls))
        self.assertIn("without detected failures", output)
        self.assertIn("could not be fully determined", output)

    def test_no_flatpak_remotes_or_updates_and_no_snap_updates(self):
        for setting in ("FLATPAK_REMOTES=''", "FLATPAK_UPDATES=''"):
            with self.subTest(setting=setting):
                output, calls = self.run_script(setting + "\nSNAP_UPDATES='All snaps up to date.'")
                self.assertNotIn("flatpak --system update -y", calls)
                self.assertNotIn("snap refresh", calls)
                self.assertIn("without detected failures", output)

    def test_declined_updates_are_summarized_without_failure(self):
        output, calls = self.run_script("ask_yes_no() { return 1; }", args="")
        for command in ("flatpak --system update -y", "snap refresh", "fwupdmgr update --no-reboot-check --assume-yes"):
            self.assertNotIn(command, calls)
        summary = output.split("==> Update summary", 1)[1]
        self.assertIn("Updates declined by user:", summary)
        for label in ("system Flatpak updates", "Snap updates", "firmware installation"):
            self.assertIn(label, summary)
        self.assertIn("fwupdmgr get-devices --json", calls)

    def test_dnf_failure_stops_remaining_stages_and_summarizes(self):
        output, calls = self.run_script("DNF_RC=1", expected=1)
        self.assertEqual(calls, ["lock", DF_CALL, "dnf upgrade --refresh -y",
                                 "dnf needs-restarting --help",
                                 "dnf needs-restarting --reboothint",
                                 "fwupdmgr --help", "fwupdmgr get-devices --json"])
        self.assertIn("1 failed operation(s)", output)
        self.assertIn("later stages were not attempted", output)
        self.assertIn("No reboot or shutdown is currently recommended", output)

    def test_dnf_failure_still_reports_restart_and_check_failures(self):
        output, _ = self.run_script("DNF_RC=7\nDNF_REBOOT_RC=1\nFW_REBOOT_RC=1", expected=1)
        self.assertIn("DNF package update (exit 7)", output)
        self.assertIn("A reboot is recommended for package updates", output)
        self.assertIn("Firmware reboot check (exit 1)", output)
        self.assertIn("2 failed operation(s)", output)
        self.assertEqual(output.count("==> Update summary"), 1)

    def test_skip_reboot_check_preserves_dnf_failure(self):
        output, calls = self.run_script("DNF_RC=7", args="--skip-reboot-check --yes",
                                        expected=1)
        self.assertEqual(calls, ["lock", DF_CALL, "dnf upgrade --refresh -y"])
        self.assertIn("DNF package update (exit 7)", output)
        self.assertIn("1 failed operation(s)", output)
        self.assertIn("Package and firmware restart checks were skipped", output)
        self.assertNotIn("restart checks were still attempted", output)

    def test_unexpected_exit_preserves_status_and_prints_one_summary(self):
        for body in ("return 7", "exit 7", "false"):
            with self.subTest(body=body):
                status = 1 if body == "false" else 7
                output, calls = self.run_script(
                    f"update_flatpak_if_installed() {{ {body}; }}", expected=status)
                self.assertEqual(output.count("==> Update summary"), 1)
                self.assertIn("exited unexpectedly", output)
                self.assertIn("Restart requirements were not fully checked", output)
                self.assertEqual(calls, ["lock", DF_CALL, "dnf upgrade --refresh -y"])

    def test_valid_omitted_firmware_defaults(self):
        for device in ({}, {"UpdateState": 4}, {"Flags": []}):
            data = shlex.quote(json.dumps({"Devices": [device]}))
            output, _ = self.run_script(f"FW_DEVICES_JSON={data}")
            self.assertIn("without detected failures", output)
            self.assertEqual("A reboot is required" in output, device.get("UpdateState") == 4)

    def test_restart_status_combinations(self):
        for dnf_status, firmware_status in ((0, 2), (1, 2), (0, 0), (1, 0)):
            with self.subTest(dnf=dnf_status, firmware=firmware_status):
                output, _ = self.run_script(
                    f"DNF_REBOOT_RC={dnf_status}\nFW_REBOOT_RC={firmware_status}")
                self.assertEqual("A reboot is recommended for package updates." in output, dnf_status == 1)
                self.assertEqual("A reboot is required to complete pending firmware updates" in output, firmware_status == 0)
                self.assertEqual("No reboot or shutdown is currently recommended" in output,
                                 dnf_status == 0 and firmware_status == 2)

    def test_pending_firmware_restart_without_new_installation(self):
        output, calls = self.run_script("FW_QUERY_RC=2\nFW_REBOOT_RC=0")
        self.assertIn("A reboot is required to complete pending firmware updates", output)
        self.assertNotIn("fwupdmgr update --no-reboot-check --assume-yes", calls)

    def test_unavailable_dnf_check_does_not_skip_firmware_check(self):
        output, calls = self.run_script("DNF_HELP_RC=1\nFW_REBOOT_RC=0")
        self.assertIn("fwupdmgr get-devices --json", calls)
        self.assertIn("A reboot is required to complete pending firmware updates", output)
        self.assertIn("could not be fully determined", output)

    def test_unsupported_firmware_check_is_unknown_not_failure(self):
        for setting in ("HAVE_PYTHON=0", "FW_JSON_SUPPORTED=0"):
            with self.subTest(setting=setting):
                output, calls = self.run_script(setting)
                self.assertNotIn("fwupdmgr get-devices --json", calls)
                self.assertIn("could not be fully determined", output)
                self.assertNotIn("No reboot or shutdown is currently recommended", output)

    def test_reboot_check_failures_are_counted(self):
        for setting, label in (("DNF_REBOOT_RC=2", "DNF reboot check"),
                               ("FW_REBOOT_RC=1", "Firmware reboot check"),
                               ("FW_HELP_RC=1", "Firmware reboot-check capability query")):
            with self.subTest(setting=setting):
                output, _ = self.run_script(setting, expected=1)
                self.assertIn(label, output)
                self.assertIn("1 failed operation(s)", output)
                self.assertIn("could not be fully determined", output)

    def test_user_flatpak_runs_before_firmware_and_failure_is_named(self):
        output, calls = self.run_script(r'''
SUDO_USER=alice
id() { printf '1000\n'; }
getent() { printf 'alice:x:1000:1000::/home/alice:/bin/bash\n'; }
runuser() {
  printf 'runuser %s\n' "$*" >> "$TRACE"
  while [[ "$1" != flatpak ]]; do shift; done
  shift
  if [[ "$2" == update ]]; then return 1; fi
  flatpak "$@"
}
''', expected=1)
        self.assertIn("user (alice) Flatpak installation", output)
        user_install = next(i for i, call in enumerate(calls)
                            if call.startswith("runuser ") and call.endswith("--user update -y"))
        self.assertLess(user_install, calls.index("fwupdmgr update --no-reboot-check --assume-yes"))

    def test_dry_run_previews_space_check_without_running_commands(self):
        output, calls = self.run_script(args="--dry-run")
        self.assertEqual(calls, [])
        self.assertLess(output.index("require at least 10% and 10 GB available on /"),
                        output.index("dnf upgrade --refresh"))
        self.assertLess(output.index("query Snap updates"), output.index("query firmware updates last"))
        self.assertIn("without a reboot prompt", output)
        self.assertIn("check package and firmware restart requirements", output)

    def test_dry_run_reports_skipped_reboot_checks(self):
        output, calls = self.run_script(args="--dry-run --skip-reboot-check")
        self.assertEqual(calls, [])
        self.assertIn("skip package and firmware restart checks (--skip-reboot-check)", output)
        self.assertNotIn("check package and firmware restart requirements", output)

    def test_eof_never_accepts_default_yes(self):
        output, calls = self.run_script(args="")
        self.assertNotIn("flatpak --system update -y", calls)
        self.assertNotIn("snap refresh", calls)
        self.assertFalse(any(call.startswith("fwupdmgr update ") for call in calls))
        self.assertIn("No answer received", output)
        self.assertIn("Updates declined by user", output)

    def test_explicit_blank_answers_keep_interactive_defaults(self):
        _, calls = self.run_script(args="", answers="\n\n\n")
        self.assertIn("flatpak --system update -y", calls)
        self.assertIn("snap refresh", calls)
        self.assertFalse(any(call.startswith("fwupdmgr update ") for call in calls))

    def test_yes_is_forwarded_to_firmware_without_allowing_reboot(self):
        _, calls = self.run_script()
        self.assertIn("fwupdmgr refresh --force --assume-yes", calls)
        self.assertIn("fwupdmgr update --no-reboot-check --assume-yes", calls)
        _, calls = self.run_script(args="", answers="n\nn\ny\n")
        self.assertIn("fwupdmgr update --no-reboot-check", calls)
        self.assertNotIn("fwupdmgr update --no-reboot-check --assume-yes", calls)

    def test_hidden_flatpak_update_reaches_installation(self):
        _, calls = self.run_script("HIDDEN_FLATPAK_UPDATE=1")
        self.assertIn("flatpak --system update -y", calls)

    def test_flatpak_warning_is_not_mistaken_for_an_update(self):
        output, calls = self.run_script("FLATPAK_UPDATES=''\nFLATPAK_WARNING=1")
        self.assertIn("Warning: example diagnostic", output)
        self.assertNotIn("flatpak --system update -y", calls)

    def test_interrupted_commands_stop_all_later_stages(self):
        cases = (
            ("DNF_RC", "dnf upgrade --refresh -y"),
            ("FLATPAK_REMOTES_RC", "flatpak --system remotes --columns=name"),
            ("FLATPAK_QUERY_RC", "flatpak --system remote-ls --updates --all --columns=ref"),
            ("FLATPAK_UPDATE_RC", "flatpak --system update -y"),
            ("SNAP_QUERY_RC", "snap refresh --list"),
            ("SNAP_UPDATE_RC", "snap refresh"),
            ("FW_REFRESH_RC", "fwupdmgr refresh --force --assume-yes"),
            ("FW_QUERY_RC", "fwupdmgr get-updates"),
            ("FW_UPDATE_RC", "fwupdmgr update --no-reboot-check --assume-yes"),
            ("DNF_HELP_RC", "dnf needs-restarting --help"),
            ("DNF_REBOOT_RC", "dnf needs-restarting --reboothint"),
            ("FW_REBOOT_RC", "fwupdmgr get-devices --json"),
        )
        for setting, last_command in cases:
            for status in (130, 143):
                with self.subTest(setting=setting, status=status):
                    output, calls = self.run_script(f"{setting}={status}", expected=status)
                    self.assertEqual(calls[-1], last_command)
                    self.assertIn("Update run interrupted", output)
                    self.assertNotIn("without detected failures", output)
                    self.assertEqual(output.count("==> Update summary"), 1)

    def test_interrupted_firmware_parser_preserves_status_and_stops_run(self):
        for status in (130, 143):
            with self.subTest(status=status):
                output, calls = self.run_script(f'''
parse_firmware_restart_state() {{
  printf 'firmware parser\\n' >> "$TRACE"
  return {status}
}}
''', expected=status)
                self.assertEqual(calls[-2:], ["fwupdmgr get-devices --json", "firmware parser"])
                self.assertIn("Update run interrupted", output)
                self.assertNotIn("invalid device data", output)
                self.assertNotIn("without detected failures", output)
                self.assertNotIn("No reboot or shutdown is currently recommended", output)
                self.assertEqual(output.count("==> Update summary"), 1)

    def test_actual_signals_stop_later_stages(self):
        for signal, status in (("INT", 130), ("TERM", 143)):
            with self.subTest(signal=signal):
                output, calls = self.run_script(
                    f'dnf() {{ kill -{signal} "$BASHPID"; }}', expected=status)
                self.assertEqual(calls, ["lock", DF_CALL])
                self.assertIn(f"interrupted by {signal}", output)

    def test_firmware_capability_flags_do_not_imply_pending_restart(self):
        for state in (None, 0, 2):
            with self.subTest(state=state):
                device = {"Flags": ["needs-reboot", "needs-shutdown"]}
                if state is not None:
                    device["UpdateState"] = state
                data = shlex.quote(json.dumps({"Devices": [device]}))
                output, _ = self.run_script(f"FW_DEVICES_JSON={data}")
                self.assertIn("No reboot or shutdown is currently recommended", output)

    def test_firmware_pending_and_shutdown_states(self):
        for state in (1, 4):
            for shutdown in (False, True):
                with self.subTest(state=state, shutdown=shutdown):
                    devices = [{"UpdateState": state, "Flags": [
                        "needs-shutdown" if shutdown else "needs-reboot"]}]
                    # A second reboot requirement must not replace a full shutdown.
                    devices.append({"UpdateState": 4, "Flags": ["needs-reboot"]})
                    data = shlex.quote(json.dumps({"Devices": devices}))
                    output, _ = self.run_script(f"FW_DEVICES_JSON={data}\nDNF_REBOOT_RC=1")
                    if shutdown:
                        self.assertIn("require a full shutdown and power-on", output)
                        self.assertNotIn("A reboot is recommended for package updates", output)
                        self.assertIn("will cover both", output)
                    else:
                        self.assertIn("A reboot is required to complete pending firmware updates", output)

    def test_bad_firmware_json_is_a_failure_not_a_clean_reboot_check(self):
        for data in ("", "not json", "null", "[]", "42", "{}", '{"Devices":null}', '{"Devices":[null]}',
                     '{"Devices":[{"UpdateState":999}]}', '{"Devices":[{"Flags":1}]}'):
            with self.subTest(data=data):
                output, _ = self.run_script(f"FW_DEVICES_JSON={shlex.quote(data)}", expected=1)
                self.assertIn("invalid device data", output)
                self.assertIn("could not be fully determined", output)
                self.assertNotIn("No reboot or shutdown is currently recommended", output)

    def test_old_fwupd_without_check_reboot_command_uses_device_state(self):
        output, calls = self.run_script("FW_CHECK_SUPPORTED=0\nFW_REBOOT_RC=0")
        self.assertIn("fwupdmgr get-devices --json", calls)
        self.assertIn("A reboot is required to complete pending firmware updates", output)

    def test_user_flatpak_does_not_inherit_root_paths_or_session(self):
        output, _ = self.run_script(r'''
SUDO_USER=alice
id() { printf '987654\n'; }
getent() { printf 'alice:x:987654:987654::/home/alice:/bin/bash\n'; }
export XDG_DATA_HOME=/root/data XDG_CONFIG_HOME=/root/config XDG_CACHE_HOME=/root/cache
export FLATPAK_USER_DIR=/root/flatpak XDG_RUNTIME_DIR=/root/runtime DBUS_SESSION_BUS_ADDRESS=root-bus
runuser() {
  shift 3
  local -a command=()
  while [[ "$1" != flatpak ]]; do command+=("$1"); shift; done
  "${command[@]}" bash -c '
    [[ "$HOME" == /home/alice ]] || exit 99
    [[ -z ${XDG_DATA_HOME+x}${XDG_CONFIG_HOME+x}${XDG_CACHE_HOME+x} ]] || exit 99
    [[ -z ${FLATPAK_USER_DIR+x}${XDG_RUNTIME_DIR+x}${DBUS_SESSION_BUS_ADDRESS+x} ]] || exit 99
    printf "User environment verified\n" >&2
  '
}
''')
        self.assertIn("User environment verified", output)
        self.assertIn("without detected failures", output)

    def test_help_documents_custom_flatpak_path_without_running_commands(self):
        output, calls = self.run_script(args="--help")
        self.assertIn("--user-flatpak-dir PATH", output)
        self.assertIn("absolute", output)
        self.assertIn("non-root user invoking sudo", output)
        self.assertEqual(calls, [])

    def test_help_documents_skip_reboot_check_without_running_commands(self):
        for option in ("--help", "-h"):
            with self.subTest(option=option):
                output, calls = self.run_script(args=option)
                self.assertEqual(calls, [])
                self.assertIn("at least 10% and 10 GB available on /", output)
                self.assertIn("[--skip-reboot-check]", output)
                self.assertIn("Skip package and firmware restart checks.", output)
                self.assertIn("full shutdown", output)

    def test_custom_flatpak_path_rejects_invalid_arguments_before_updates(self):
        for args in ("--user-flatpak-dir", "--user-flatpak-dir ''",
                     "--user-flatpak-dir relative/path",
                     "--user-flatpak-dir --yes"):
            with self.subTest(args=args):
                output, calls = self.run_script(args=args, expected=1)
                self.assertIn("requires an absolute path", output)
                self.assertEqual(calls, [])

    def test_equals_option_values_are_rejected_before_updates(self):
        for args in ("--user-flatpak-dir=", "--user-flatpak-dir=/custom/flatpak"):
            with self.subTest(args=args):
                output, calls = self.run_script(args=args, expected=1)
                self.assertIn("unknown argument", output)
                self.assertEqual(calls, [])

    def test_custom_flatpak_path_requires_valid_sudo_user(self):
        for setup in ("", "SUDO_USER=root", "SUDO_USER=missing\nid() { return 1; }"):
            with self.subTest(setup=setup):
                output, calls = self.run_script(
                    setup, args="--user-flatpak-dir /custom/flatpak", expected=1)
                self.assertIn("requires a valid non-root SUDO_USER", output)
                self.assertEqual(calls, [])

    def test_custom_flatpak_path_is_literal_and_only_used_as_user(self):
        # Include shell syntax and spaces to catch unsafe argument construction.
        path = "/custom data/$(exit 99); 'flatpak'=data"
        setup = r'''
SUDO_USER=alice
id() { printf '987654\n'; }
getent() { printf 'alice:x:987654:987654::/home/alice:/bin/bash\n'; }
export FLATPAK_USER_DIR=/root/flatpak XDG_DATA_HOME=/root/data
runuser() {
  [[ "$1" == -u && "$2" == alice && "$3" == -- ]] || return 99
  shift 3
  local -a command=()
  while [[ "$1" != flatpak ]]; do command+=("$1"); shift; done
  "${command[@]}" bash -c '
    [[ "$FLATPAK_USER_DIR" == "$EXPECTED_PATH" ]] || exit 99
    [[ "$HOME" == /home/alice && -z ${XDG_DATA_HOME+x} ]] || exit 99
  ' || return $?
  printf 'custom user environment verified\n' >> "$TRACE"
  shift
  flatpak "$@"
}
'''
        setup += "\nexport EXPECTED_PATH=" + shlex.quote(path)
        output, calls = self.run_script(
            setup, args="--yes --user-flatpak-dir " + shlex.quote(path))
        self.assertEqual(calls.count("custom user environment verified"), 3)
        self.assertIn("flatpak --user update -y", calls)
        self.assertIn("flatpak --system update -y", calls)
        self.assertIn("without detected failures", output)

        output, calls = self.run_script(setup, args="--dry-run --user-flatpak-dir " + shlex.quote(path))
        self.assertIn("Personal Flatpak installation for alice: " + path, output)
        self.assertEqual(calls, [])


# The test copy redirects fixed hardware and state paths. Keep the actual
# decision logic, JSON/TOML parsers, timeout worker and command dispatch.
FAKE_HTTP = '''
from pathlib import Path
class Connection:
    def __init__(self, host, timeout):
        self.host = host
    def request(self, method, path, headers):
        with Path("requests").open("a") as log:
            print(self.host, path, file=log)
        if Path("error").exists():
            raise OSError("untrusted response")
        if Path("tls").exists():
            import ssl
            raise ssl.SSLError("untrusted response")
    def getresponse(self):
        self.status = 503 if Path("503").exists() else 200
        return self
    def read(self, limit):
        return Path(self.host).read_bytes()[:limit]
    def close(self):
        pass
http.client.HTTPSConnection = Connection
'''

FAKE_RPM_DB = r'''
class MockIndex:
    def __init__(self, rows):
        self.rows = rows

    def __iter__(self):
        for self.number, value in self.rows:
            yield value

    def instance(self):
        return self.number

    def instances(self):
        return [(number, 0) for number in self.number]

class MockDatabase:
    def dbCookie(self):
        return Path("cookie").read_text()

    def dbMatch(self, tag, name):
        assert tag == "name"
        data = json.loads(Path("database").read_text())
        if name == "fedora-gpg-keys":
            return [data["package"]]
        assert name == "gpg-pubkey"
        return MockIndex(data["keys"])

    def dbIndex(self, tag):
        assert tag == "name"
        data = json.loads(Path("database").read_text())
        if data.get("race"):
            Path("cookie").write_text("another-change")
        return MockIndex([(offsets, name) for name, offsets in data["index"].items()])

def rpm_database():
    return MockDatabase()
'''

FAKE_RPM = r'''#!/usr/bin/python3 -I
from pathlib import Path
import sys
tool = Path(sys.argv[0]).name
args = sys.argv[1:]
with Path("trace").open("a") as log:
    print(tool, *args, file=log)
if tool == "rpmkeys":
    assert args[:4] == ["--define", "_pkgverify_level all", "--checksig", "--"]
else:
    assert args[:4] == ["-qp", "--queryformat", r"%{NAME}-%{EPOCHNUM}:%{VERSION}-%{RELEASE}.%{ARCH}\n", "--"]
for name in args[4:]:
    content = Path(name).read_text()
    if not content.startswith("signed:"):
        sys.exit(1)
    if tool == "rpm":
        print(content.split(":", 1)[1])
'''

FAKE_REPOS = r'''#!/usr/bin/python3 -I
from pathlib import Path
import json
import sys

args = sys.argv[1:]
def option(key):
    return next(x.split(key, 1)[1] for x in args if x.startswith(key))

if args[-2:] == ["offline", "reboot"]:
    assert args[:2] == ["--setopt=assumeyes=False", "--setopt=defaultyes=False"]
    with Path("trace").open("a") as trace:
        print("dnf", *args, file=trace)
    failure = Path("native")
    mode = failure.read_text() if failure.exists() else ""
    target = 46 if mode == "wrong" else 45
    print(f"The system will now reboot to upgrade to release version {target}.", flush=True)
    print("Is this ok [y/N]: ", file=sys.stderr, end="", flush=True)
    if mode == "unplug":
        Path("power/AC/online").write_text("0")
    elif mode == "conflict":
        Path("etc-update").touch()
    elif mode == "stale":
        Path("cookie").write_text("stale")
    elif mode == "changed":
        Path(Path("package-path").read_text()).write_text("replacement")
    answer = sys.stdin.readline()
    if answer.lower() == "y\n":
        Path("approved").touch()
        if mode == "failure":
            sys.exit(1)
        Path("offline/offline-transaction-state.toml").write_bytes(Path("ready").read_bytes())
        Path("system-update").symlink_to(Path("offline").absolute())
    sys.exit()

release = option("--releasever=")
tmp = Path(option("--setopt=system_cachedir="))
assert tmp.parent == Path.cwd() and option("--setopt=cachedir=") == str(tmp)
assert "--assumeno" in args and "--setopt=*.skip_if_unavailable=False" in args
mode = Path("fail-" + release)
mode = mode.read_text() if mode.exists() else ""
if mode == "after" and Path("updated").exists():
    mode = "unavailable"
with Path("trace").open("a") as trace:
    step = "variables" if "--dump-variables" in args else "packages" if "repoquery" in args else args[-3]
    print("repositories", release, step, file=trace)
if "--dump-variables" in args:
    print("======== Variables: ========")
    print("arch = x86_64")
    print("basearch =", "aarch64" if mode == "variables" else "x86_64")
    print("releasever =", "41" if mode == "override" else release)
    sys.exit()
if "repoquery" in args:
    assert "--cacheonly" in args and "--available" in args and any(tmp.iterdir())
    assert args[-1] == r"%{repoid} %{name} %{version} %{release} %{arch}\n"
    arch = "aarch64" if mode == "arch" else "x86_64"
    print("fedora fedora-release-common", "41" if mode == "marker" else release, f"1.fc{release} noarch")
    print(f"fedora rpm 4.20.1 1.fc{release}", arch)
    print("updates kernel-core 6.12.1", "1.fc41" if mode == "build" else f"1.fc{release}", arch)
    print("third-party editor 2.0 1", "aarch64" if mode == "foreign" else "noarch")
    sys.exit()
assert not list(tmp.iterdir())
assert args[-4:] in (["repo", "list", "--enabled", "--json"], ["repo", "info", "--enabled", "--json"])
rows = []
for name in ["fedora", "updates", "third-party"]:
    if mode == "missing" and name == "fedora":
        continue
    row = dict(id=name, name=f"{name} {release} - x86_64", is_enabled=True)
    if args[-3] == "info":
        assert "--refresh" in args
        if mode == "timeout":
            print("updates", file=sys.stderr)
            sys.exit(124)
        if mode == "unavailable":
            print("third-party 404", file=sys.stderr)
            sys.exit(1)
        if mode == "invalid":
            print("bad json")
            sys.exit()
        if mode == "skipped" and name == "third-party":
            continue
        row.update(skip_if_unavailable=False, pkgs=0 if mode == "empty" else 7,
                   available_pkgs=0 if mode == "excluded" else 6, pkg_gpgcheck=True, type="rpm-md",
                   base_url=[], metalink=f"https://mirrors.fedoraproject.org/metalink?repo={name}-{release}&arch=x86_64",
                   revision="1732541200", timestamp=1732541200, repo_gpgcheck=False)
        row["mirrorlist"] = ""
        if name == "updates":
            row["metalink"] = f"https://mirrors.fedoraproject.org/metalink?repo=updates-released-f{release}&arch=x86_64"
        if mode == "url" and name == "fedora":
            row.update(base_url=["https://mirror.invalid/releases/41/Everything/aarch64/os/"], metalink="")
        if mode == "metalink" and name == "updates":
            row["metalink"] = row["metalink"].replace("x86_64", "aarch64")
        if mode != "stale":
            directory = tmp / (name + "-0123456789abcdef") / "repodata"
            directory.mkdir(parents=True)
            (directory / "repomd.xml").write_text('<repomd xmlns="http://linux.duke.edu/metadata/repo"><revision>1732541200</revision></repomd>')
    rows.append(row)
print(json.dumps(rows))
'''

UPGRADE_MOCKS = r'''
require_fedora() { FEDORA_VERSION="${RELEASE:-44}"; }
upgrade_terminal() { return 0; }
dnf() {
  printf 'dnf %s\n' "$*" >> "$TRACE"
  while [[ "$1" == --setopt=* ]]; do shift; done
  case "$*" in
    --version) echo "dnf5 version ${VERSION:-5.4.10.0}" ;;
    'system-upgrade download --help'|'offline status --help'|'offline reboot --help'|'check-upgrade --help')
      return "${CAP_RC:-0}" ;;
    'needs-restarting --help') return "${DNF_HELP_RC:-0}" ;;
    'needs-restarting --reboothint')
      if [[ -e updated ]]; then return "${AFTER_REBOOT_RC:-${DNF_REBOOT_RC:-0}}"; fi
      return "${DNF_REBOOT_RC:-0}" ;;
    'upgrade --refresh'|'upgrade --refresh -y'|'upgrade --refresh --releasever='*)
      printf updated > updated
      printf '%s' "${PRE_DOWNLOAD_COOKIE:-changed}" > cookie
      return "${DNF_RC:-0}" ;;
    'check-upgrade --refresh --releasever='*) return "${CHECK_RC:-0}" ;;
    'system-upgrade download --releasever='*)
      if [[ ${DOWNLOAD_RC:-0} != 0 ]]; then echo "signature or dependency error" >&2; return "$DOWNLOAD_RC"; fi
      if [[ -n ${DOWNLOAD_COOKIE:-} ]]; then printf '%s' "$DOWNLOAD_COOKIE" > cookie; fi
      cat template > offline/offline-transaction-state.toml
      cat payload > offline/transaction.json
      cat signed > "$(<package-path)"
      if [[ $(<group-path) == /* ]]; then mkdir -p downloads/comps/{groups,environments}; fi
      cat group > "$(<group-path)"
      cat environment > "$(<environment-path)" ;;
    'offline status')
      if [[ -f offline/offline-transaction-state.toml ]]; then
        printf 'An offline transaction was initiated by the following command:\n\tdnf system-upgrade download\n'
      else
        echo 'No offline transaction is stored.'
      fi ;;
    *) echo "Unexpected DNF command" >&2; exit 99 ;;
  esac
}
'''

def release_entry(version):
    return dict(version=str(version), variant="KDE",
                link=f"https://download.fedoraproject.org/pub/fedora/linux/releases/{version}/KDE/file.iso")


class UpgradeTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.env = isolated_env(self.home)
        self.script = self.home / "update a;$(exit 77)'x.sh"
        source = SCRIPT.read_text()
        source = source.replace("def fetch(host, path):", FAKE_HTTP + "\ndef fetch(host, path):")
        source = source.replace("dt.datetime.now(dt.timezone.utc).date()", 'date(Path("today").read_text())')
        source = source.replace("def rpm_database():\n    import rpm\n    ts = rpm.TransactionSet()\n"
                                "    ts.openDB()\n    return ts", FAKE_RPM_DB)
        for path, dest in [("/usr/lib/sysimage/libdnf5/offline", "offline"), ("/var/lib/dnf/offline", "downloads"),
                           ("/etc/pki/rpm-gpg", "keys"),
                           ("/system-update", "system-update"), ("/etc/system-update", "etc-update"),
                           ("/sys/class/power_supply", "power"), ("/sys/class/dmi/id/chassis_type", "chassis"),
                           ("/var/lib/PackageKit", "packagekit"), ("/var/tmp", "")]:
            source = source.replace('"' + path + '"', '"' + str(self.home / dest) + '"')
        self.assertIn("http.client.HTTPSConnection = Connection", source)
        self.assertNotIn("import rpm", source)
        self.assertNotIn('Path("/', source.replace('Path("' + str(self.home), 'Path("fixture'))
        self.script.write_text(source.replace("os.uname().machine", '"x86_64"'))
        for tool in ("rpm", "rpmkeys"):
            self.write("bin/" + tool, FAKE_RPM)
            (self.home / "bin" / tool).chmod(0o700)
        (self.home / "bin/dnf").write_text(FAKE_REPOS)
        (self.home / "bin/dnf").chmod(0o700)
        self.write("today", "2026-12-15")
        self.write("cookie", "initial")
        (self.home / "downloads/packages").mkdir(parents=True)
        self.write("chassis", "10")
        self.write("power/AC/type", "Mains")
        self.write("power/AC/online", "1")
        self.write("power/BAT0/type", "Battery")
        (self.home / "offline/packages").mkdir(parents=True)
        for folder in ("offline", "downloads"):
            (self.home / folder / "comps").mkdir()
        self.feeds()
        self.transaction()

    def write(self, name, value):
        path = self.home / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(value)

    def feeds(self, versions=(45, 43, 44, 45, "46 Beta"), released="2026-11-03", extra=()):
        self.write("fedoraproject.org", json.dumps([release_entry(v) for v in versions]))
        rows = [dict(name=str(v), releaseDate=released if v == 45 else "2025-01-01",
                     eolFrom="2026-12-02" if v < 44 else "2028-01-01") for v in (42, 43, 44, 45)]
        self.write("endoflife.date", json.dumps(dict(result=dict(name="fedora", releases=rows + list(extra)))))

    def transaction(self, version=2, existing=False, cookie="changed", target=45, status="download-complete",
                    installed=44):
        text = f'''[offline-transaction-state]
state_version = {version}
status = "{status}"
system_releasever = "{installed}"
target_releasever = "{target}"
verb = "system-upgrade download"
cmd_line = "dnf system-upgrade download --releasever={target}"
cachedir = "/var/cache/libdnf5"
module_platform_id = ""
poweroff_after = false
'''
        if version == 2:
            text += f'rpmdb_cookie = "{cookie}"\n'
        package_path = "./packages/example.rpm" if version == 1 else str(self.home / "downloads/packages/example.rpm")
        rpm = dict(nevra=f"fedora-release-common-{target}-1.noarch", action="Upgrade", reason="Dependency",
                   repo_id="fedora", package_path=package_path)
        replaced = dict(nevra=f"fedora-release-common-{installed}-1.noarch", action="Replaced",
                        reason="Dependency", repo_id="@System")
        # DNF5 5.2.18.0 stored both kinds together. 5.4.10.0 separates them.
        group_path = "./comps/core.xml" if version == 1 else str(self.home / "downloads/comps/groups/core.xml")
        env_path = "./comps/kde.xml" if version == 1 else str(self.home / "downloads/comps/environments/kde.xml")
        group = dict(id="core", action="Upgrade", reason="User", repo_id="fedora",
                     package_types="mandatory, default", group_path=group_path)
        environment = dict(id="kde", action="Upgrade", repo_id="fedora", environment_path=env_path)
        payload = json.dumps(dict(version="1.0", rpms=[rpm, replaced], groups=[group], environments=[environment]))
        self.write("group-path", group_path if version == 2 else "offline/comps/core.xml")
        self.write("environment-path", env_path if version == 2 else "offline/comps/kde.xml")
        self.write("group", "<comps><group><id>core</id></group></comps>")
        self.write("environment", "<comps><environment><id>kde</id></environment></comps>")
        self.write("signed", f"signed:fedora-release-common-0:{target}-1.noarch")
        self.write("package-path", package_path if version == 2 else "offline/packages/example.rpm")
        self.write("payload", payload)
        self.write("template", text)
        self.write("ready", text.replace("download-complete", "ready"))
        if existing:
            self.write("offline/offline-transaction-state.toml", text)
            self.write("offline/transaction.json", payload)
            for filename, fixture in (("package-path", "signed"), ("group-path", "group"),
                                      ("environment-path", "environment")):
                self.write((self.home / filename).read_text(), (self.home / fixture).read_text())

    def invoke(self, setup="", args="--system-upgrade", answers="", expected=0, command=None, terminal=False):
        trace = self.home / "trace"
        (self.home / "updated").unlink(missing_ok=True)
        trace.write_text("")
        mocks = MOCKS + UPGRADE_MOCKS + "\n" + setup
        # Native DNF confirmation must be read from a terminal, even in the mock.
        if terminal:
            master, slave = os.openpty()
            os.write(master, answers.encode() + b"\x04")
        try:
            result = subprocess.run(["bash", "-c", mocks + "\n" + (command or "main " + args),
                                     "test", str(self.script), str(trace)], cwd=self.home, env=self.env,
                                    stdin=slave if terminal else None, input=None if terminal else answers,
                                    capture_output=True, text=True, timeout=12)
        finally:
            if terminal:
                os.close(master)
                os.close(slave)
        self.assertEqual(result.returncode, expected, result.stdout + result.stderr)
        self.assertNotIn("Unexpected DNF command", result.stderr)
        self.assertNotIn("command not found", result.stderr)
        return result.stdout, result.stderr, trace.read_text().splitlines()

    def test_release_dates_and_copy_command(self):
        for start in ("2026-11-03", "2024-02-29", "2025-12-30"):
            self.feeds(released=start)
            for age in (0, 41, 42, 43):
                day = datetime.date.fromisoformat(start) + datetime.timedelta(days=age)
                self.write("today", str(day))
                out, err, calls = self.invoke(args="--yes")
                self.assertNotIn("recommended next step", out.lower())
                if age < 42:
                    self.assertIn(f"another {42-age} day", err)
                    self.assertIn(str(day + datetime.timedelta(days=42-age)), err)
                    self.assertNotIn("--system-upgrade", err)
                else:
                    self.assertEqual(shlex.split(err.splitlines()[-1]),
                                     ["sudo", "bash", str(self.script), "--system-upgrade"])
                self.assertFalse(any("system-upgrade" in c for c in calls))

    def test_versions_and_lifecycle(self):
        for installed in (42, 43, 44, 45, 46):
            _, err, _ = self.invoke(f"RELEASE={installed}", args="--yes")
            if installed < 45:
                self.assertIn(f"Next: Fedora {installed+1}", err)
                self.assertIn("Latest stable: Fedora 45", err)
                self.assertIn("--system-upgrade", err)
            elif installed == 45:
                self.assertEqual(err, "")
            else:
                self.assertIn("stale", err)
        self.feeds((46, 44, 45), extra=[dict(name="46", releaseDate="2026-12-14")])
        self.assertIn("--system-upgrade", self.invoke(args="--yes")[1])
        self.assertIn("another 41", self.invoke("RELEASE=45", args="--yes")[1])
        for bad in ("2027-01-01", "bad", "$(touch PWNED)", None):
            self.feeds(released=bad)
            err = self.invoke(args="--yes")[1]
            self.assertIn("age is unknown", err)
            self.assertNotIn("--system-upgrade", err)
        self.feeds(extra=[dict(name="45", releaseDate="2026-01-01")])
        self.assertIn("unknown", self.invoke(args="--yes")[1])
        self.feeds((44, 46, "45 Beta", "$(touch PWNED)"))
        self.assertIn("Cannot verify", self.invoke(expected=1)[1])
        self.assertFalse((self.home / "PWNED").exists())

    def test_advisory_failures_preserve_results(self):
        for setup, status, args in (("", 0, "--yes"), ("DNF_RC=7", 1, "--yes"),
                                    ("FLATPAK_UPDATE_RC=1\nSNAP_UPDATE_RC=1\nFW_UPDATE_RC=1", 1, "--yes"),
                                    ("DNF_REBOOT_RC=1", 0, "--yes"), ("HAVE_FWUPD=0", 0, ""),
                                    ('FW_DEVICES_JSON=\'{"Devices":[{"UpdateState":4,"Flags":["needs-shutdown"]}]}\'', 0, ""),
                                    ("", 0, "--yes --skip-reboot-check")):
            baseline = self.invoke(setup + "\nrun_advisory() { :; }", args, expected=status)
            for failure in ("exit 77", "return 9", 'echo "$MISSING_VALUE"', "exit 127"):
                with self.subTest(setup=setup, failure=failure):
                    out, err, calls = self.invoke(setup + "\nrelease_info() { " + failure + "; }",
                                                  args, expected=status)
                    self.assertEqual((out, calls), (baseline[0], baseline[2]))
                    self.assertEqual(out.count("==> Update summary"), 1)
                    self.assertEqual(err, baseline[1] + "[WARN] Could not verify Fedora release information. Recommendation postponed.\n")
            out, err, calls = self.invoke(setup, args, expected=status)
            self.assertEqual((out, calls), (baseline[0], baseline[2]))
            if status or "REBOOT_RC" in setup or "shutdown" in setup:
                self.assertNotIn("--system-upgrade", err)

    def test_fetch_failures_and_isolated_timeout(self):
        baseline = self.invoke("run_advisory() { :; }", "--yes")
        for file, value in (("error", ""), ("tls", ""), ("503", ""), ("fedoraproject.org", "{"),
                            ("fedoraproject.org", "x" * 1048577)):
            self.write(file, value)
            out, err, calls = self.invoke(args="--yes")
            self.assertEqual((out, calls), (baseline[0], baseline[2]))
            self.assertEqual(err.count("[WARN]"), 1)
            self.assertNotIn("untrusted", err)
            (self.home / file).unlink()
        lock = 'acquire_lock() { exec 9>lock; flock -n 9 || exit 98; }'
        start = time.monotonic()
        _, err, _ = self.invoke(lock + '''
release_info() {
  [[ ! -e /proc/$$/fd/9 ]] || exit 99
  trap "" TERM
  sleep 60
}''', "--yes")
        self.assertIn("postponed", err)
        self.assertGreater(time.monotonic() - start, 4)
        self.assertLess(time.monotonic() - start, 8)
        self.invoke(lock, "--yes")

    def test_deadline_includes_pipe_held_after_exit(self):
        lock = 'acquire_lock() { exec 9>lock; flock -n 9 || exit 98; }'
        baseline = self.invoke(lock + "\nrun_advisory() { :; }", "--yes")
        start = time.monotonic()
        out, err, calls = self.invoke(lock + '''
release_info() {
  sleep 30 >/dev/null &
  echo "$!" > descendant
  exit 77
}''', "--yes")
        self.assertLess(time.monotonic() - start, 6)
        self.assertEqual((out, calls), (baseline[0], baseline[2]))
        self.assertEqual(err.count("Recommendation postponed"), 1)
        pid = int((self.home / "descendant").read_text())
        # A dead process can briefly await reaping by the system's init.
        try:
            self.assertEqual(Path(f"/proc/{pid}/stat").read_text().split()[2], "Z")
        except FileNotFoundError:
            pass
        self.invoke(lock, "--yes")

    def test_stale_feed_even_when_intermediate_lifecycle_record_missing(self):
        self.feeds((44, "45 Beta"))
        self.write("endoflife.date", json.dumps({"result": {"name": "fedora", "releases": [
            dict(name="44", releaseDate="2026-04-28", eolFrom="2027-06-02"),
            dict(name="46", releaseDate="2026-12-01")]}}))
        out, err, _ = self.invoke(args="--yes")
        self.assertIn("without detected failures", out)
        self.assertIn("stale", err)
        self.assertNotIn("--system-upgrade", err)
        out, err, calls = self.invoke(expected=1)
        self.assertNotIn("latest verified stable", out)
        self.assertIn("Cannot verify stable Fedora 45", err)
        self.assertFalse(any(c.startswith("repositories") for c in calls))

    def test_corrupt_or_different_staged_rpm(self):
        for content, diagnostic in (("not an RPM", "signature or digest"),
                                    ("signed:other-0:45-1.noarch", "identity differs")):
            with self.subTest(content=content):
                self.transaction(existing=True, cookie="initial")
                self.write("downloads/packages/example.rpm", content)
                out, err, calls = self.invoke(answers="y\ny\n", terminal=True, expected=1)
                self.assertIn(diagnostic, err)
                self.assertNotIn("Installation has not started", out)
                self.assertTrue(any(c.startswith("rpmkeys ") for c in calls))
                self.assertFalse(any(c.endswith("offline reboot") for c in calls))
                self.assertFalse((self.home / "approved").exists())

    def test_invalid_replay_items_block_resume(self):
        for field, value in (("reason", None), ("reason", "invalid"), ("action", "Unknown"),
                             ("nevra", "bad"), ("nevra", "fedora-release-common-46-1.noarch"),
                             ("package_path", "../unrelated.rpm")):
            with self.subTest(field=field, value=value):
                self.transaction(existing=True, cookie="initial")
                payload = json.loads((self.home / "payload").read_text())
                item = payload["rpms"][0]
                if value is None:
                    del item[field]
                else:
                    item[field] = value
                self.write("offline/transaction.json", json.dumps(payload))
                _, err, calls = self.invoke(answers="y\ny\n", terminal=True, expected=1)
                self.assertIn("Cannot verify offline work", err)
                self.assertFalse(any(c.endswith("offline reboot") for c in calls))

    def test_comps_requires_matching_directory_and_xml_identity(self):
        for kind, wrong in (("group", "environments"), ("environment", "groups")):
            with self.subTest(kind=kind):
                self.transaction(existing=True, cookie="initial")
                payload = json.loads((self.home / "payload").read_text())
                item = payload[kind + "s"][0]
                path = Path(item[kind + "_path"])
                for folder in (wrong, kind + "s/nested"):
                    misplaced = path.parent.parent / folder / path.name
                    self.write(misplaced, path.read_text())
                    item[kind + "_path"] = str(misplaced)
                    self.write("offline/transaction.json", json.dumps(payload))
                    _, err, calls = self.invoke(answers="y\ny\n", terminal=True, expected=1)
                    self.assertIn("Unexpected offline file location", err)
                    self.assertFalse(any(c.endswith("offline reboot") for c in calls))
                self.transaction(existing=True, cookie="initial")
                self.write(path, f"<comps><{kind}><id>other</id></{kind}></comps>")
                self.assertIn("identity mismatch", self.invoke(expected=1)[1])

    def test_comps_directory_links_block_resume(self):
        self.transaction(existing=True, cookie="initial")
        for folder in ("comps", "comps/groups", "comps/environments"):
            with self.subTest(folder=folder):
                path = self.home / "downloads" / folder
                moved = path.rename(self.home / "redirected")
                path.symlink_to(moved)
                _, err, calls = self.invoke(answers="y\ny\n", terminal=True, expected=1)
                self.assertIn("Unexpected offline", err)
                self.assertFalse(any(c.endswith("offline reboot") for c in calls))
                path.unlink()
                moved.rename(path)

    def test_native_prompt_guards(self):
        for event, diagnostic in (("unplug", "external power"), ("changed", "changed during DNF"),
                                  ("stale", "stale"), ("wrong", "expected upgrade destination"),
                                  ("conflict", "already scheduled")):
            with self.subTest(event=event):
                self.transaction(existing=True, cookie="initial")
                self.write("native", event)
                _, err, calls = self.invoke(answers="y\ny\n", terminal=True, expected=1)
                self.assertIn("Is this ok [y/N]", err)
                self.assertIn(diagnostic, err)
                self.assertEqual(sum(c.endswith("offline reboot") for c in calls), 1)
                self.assertFalse((self.home / "approved").exists())
                self.assertFalse((self.home / "system-update").exists())
                self.write("power/AC/online", "1")
                self.write("cookie", "initial")
                (self.home / "etc-update").unlink(missing_ok=True)

    def test_no_native_consent_by_pipe_blank_or_eof(self):
        self.transaction(existing=True, cookie="initial")
        for terminal, answers, code in ((False, "y\ny\n", 1), (True, "y\n\n", 0), (True, "y\n", 1)):
            self.invoke(answers=answers, terminal=terminal, expected=code)
            self.assertFalse((self.home / "approved").exists())

    def test_recheck_after_preparation_and_fresh_old_format_verification(self):
        self.write("fail-45", "after")
        _, err, calls = self.invoke(answers="y\n", expected=1)
        self.assertIn("may have changed", err)
        self.assertFalse(any("download --releasever=" in c for c in calls))
        (self.home / "fail-45").unlink()
        self.transaction(1)
        self.write("signed", "unsigned")
        _, err, calls = self.invoke("VERSION=5.2.18.0", answers="y\n", expected=1)
        self.assertIn("signature or digest", err)
        self.assertFalse(any(c.endswith("offline reboot") for c in calls))

    def test_no_advisory_on_aborts_or_preview(self):
        for setup, args, rc in (("DNF_RC=130", "", 130), ("SNAP_QUERY_RC=143", "--yes", 143),
                                ("update_flatpak_if_installed() { exit 7; }", "", 7),
                                ("acquire_lock() { exit 1; }", "", 1), ("DF_RC=1", "", 1),
                                ("", "--dry-run", 0), ("", "--bad", 1), ("", "--help", 0)):
            self.invoke(setup, args, expected=rc)
            self.assertFalse((self.home / "requests").exists())

    def test_conflicts_and_preview(self):
        for option in ("--yes", "-y", "--skip-reboot-check", "--user-flatpak-dir /abs"):
            for args in (f"{option} --system-upgrade", f"--system-upgrade {option} --dry-run"):
                _, err, calls = self.invoke(args=args, expected=1)
                self.assertIn("conflicts", err)
                self.assertFalse(calls)
        self.invoke(args="--system-upgrade=45", expected=1)
        for args in ("--dry-run --system-upgrade", "--system-upgrade --dry-run"):
            out, _, calls = self.invoke(args=args)
            self.assertIn("44 → 45", out)
            self.assertFalse(calls)
        self.assertFalse((self.home / "requests").exists())

    def test_repository_failures(self):
        for release in (42, 43):
            for failure, message in (("timeout", "timed out"), ("unavailable", "third-party"),
                                     ("missing", "fedora"), ("stale", "fresh"), ("empty", "fresh"),
                                     ("skipped", "third-party"), ("invalid", "invalid JSON"),
                                     ("variables", "architecture"), ("override", "release or architecture"),
                                     ("arch", "fedora"), ("excluded", "fresh"), ("foreign", "third-party"),
                                     ("marker", "fedora"), ("build", "updates"),
                                     ("url", "contradicts"), ("metalink", "contradicts")):
                with self.subTest(release=release, failure=failure):
                    name = f"fail-{release}"
                    self.write(name, failure)
                    _, err, calls = self.invoke("RELEASE=42", answers="y\ny\ny\n", expected=1)
                    self.assertIn("42 → 43", err)
                    self.assertIn(message, err)
                    self.assertIn("No packages were changed", err)
                    self.assertIn("Check connectivity", err)
                    self.assertFalse(any("upgrade --refresh" in c or "--releasever=" in c for c in calls))
                    self.assertFalse((self.home / "updated").exists())
                    (self.home / name).unlink()

    def test_upgrade_order_and_both_formats(self):
        for version in (1, 2):
            self.transaction(version)
            out, err, calls = self.invoke("VERSION=5.2.18.0" if version == 1 else "", answers="yes\ny\ny\n", terminal=True)
            self.assertIn("scheduled the verified upgrade", out)
            self.assertNotIn("Update summary", out)
            self.assertEqual([x for x in calls if x.startswith("repositories") or "--setopt=" in x], [
                *[f"repositories {v} {op}" for v in (44, 45) for op in ("variables", "list", "info", "packages")],
                "dnf --setopt=assumeyes=False --setopt=*.skip_if_unavailable=False upgrade --refresh --releasever=44",
                "dnf --setopt=assumeyes=False --setopt=*.skip_if_unavailable=False check-upgrade --refresh --releasever=44",
                *[f"repositories 45 {op}" for op in ("variables", "list", "info", "packages")],
                "dnf --setopt=assumeyes=False --setopt=*.skip_if_unavailable=False system-upgrade download --releasever=45",
                "dnf --setopt=assumeyes=False --setopt=defaultyes=False offline reboot"])
            self.assertFalse(any(c.startswith(("snap ", "flatpak ", "fwupdmgr update", "fwupdmgr refresh")) for c in calls))
            (self.home / "system-update").unlink()
            shutil.rmtree(self.home / "offline")
            (self.home / "offline/packages").mkdir(parents=True)

    def key_download(self, version, change="key", target=45):
        def db_cookie(index):
            data = bytearray()
            for name, offsets in index.items():
                data.extend(name.encode())
                for offset in offsets:
                    data.extend(offset.to_bytes(4, sys.byteorder))
            return hashlib.sha256(data).hexdigest()

        key = self.home / f"keys/RPM-GPG-KEY-fedora-{target}-primary"
        self.write(key, "-----BEGIN PGP PUBLIC KEY BLOCK-----\n\ndGFyZ2V0\n=AAAA\n-----END PGP PUBLIC KEY BLOCK-----\n")
        package = dict(filenames=[str(key)], filedigestalgo=8,
                       filedigests=[hashlib.sha256(key.read_bytes()).hexdigest()])
        old = dict(arch=None, os=None, pubkeys=["b2xk"])
        added = dict(arch=None, os=None, pubkeys=["dGFy\nZ2V0\n"])
        index = {"fedora-gpg-keys": [3], "gpg-pubkey": [4], "kernel": [5, 6]}
        before = db_cookie(index)
        index["gpg-pubkey"].append(7)
        if change == "reinstalled":
            index["kernel"] = [5, 8]
        elif change == "removed":
            index["kernel"] = [5]
        elif change == "extra":
            index["another-package"] = [8]
        elif change == "replaced key":
            index["gpg-pubkey"] = [7]
        elif change == "other key":
            added["pubkeys"] = ["b3RoZXI="]
        elif change == "ordinary rpm":
            added.update(arch="noarch", os="linux")
        elif change == "tampered":
            self.write(key, key.read_text() + "\n")
        elif change == "missing":
            key.unlink()
        after = db_cookie(index)
        if change == "incomplete index":
            index["gpg-pubkey"].append(9)
        self.write("database", json.dumps(dict(package=package, keys=[[4, old], [7, added]],
                                               index=index, race=change == "race")))
        self.transaction(version, cookie=before if change == "stale state" else after,
                         installed=target - 1, target=target)
        dnf = "5.2.18.0" if version == 1 else "5.4.10.0"
        return f"RELEASE={target - 1} VERSION={dnf} PRE_DOWNLOAD_COOKIE={before} DOWNLOAD_COOKIE={after}"

    def test_target_key_only_download_both_formats(self):
        for version in (1, 2):
            with self.subTest(version=version):
                out, err, calls = self.invoke(self.key_download(version), answers="y\ny\ny\n", terminal=True)
                self.assertIn("Verified the Fedora 45 signing key", err)
                self.assertIn("scheduled the verified upgrade", out)
                self.assertTrue(any(c.startswith("rpmkeys ") for c in calls))
                self.assertTrue((self.home / "approved").exists())
                (self.home / "system-update").unlink()
                (self.home / "approved").unlink()
                shutil.rmtree(self.home / "offline")
                (self.home / "offline/packages").mkdir(parents=True)

    def test_key_import_never_masks_other_changes(self):
        for version, change in ((1, "reinstalled"), (2, "removed"), (1, "extra"), (2, "replaced key"),
                                (1, "other key"), (2, "ordinary rpm"), (1, "tampered"), (2, "missing"),
                                (1, "incomplete index"), (2, "race"), (2, "stale state")):
            with self.subTest(version=version, change=change):
                setup = self.key_download(version, change)
                out, err, calls = self.invoke(setup, answers="y\ny\ny\n", terminal=True, expected=1)
                self.assertIn("stale" if change == "stale state" else "Cannot verify RPM database changes", err)
                self.assertIn("may have changed", err)
                self.assertNotIn("Installation has not started", out)
                self.assertFalse(any(c.endswith("offline reboot") or "clean" in c for c in calls))
                self.assertEqual((self.home / "offline/transaction.json").read_bytes(),
                                 (self.home / "payload").read_bytes())
                shutil.rmtree(self.home / "offline")
                shutil.rmtree(self.home / "downloads")
                for folder in ("offline", "downloads"):
                    for subdir in ("packages", "comps"):
                        (self.home / folder / subdir).mkdir(parents=True)

    def test_key_exception_ends_before_reboot_and_resume(self):
        self.write("native", "stale")
        _, err, _ = self.invoke(self.key_download(1), answers="y\ny\ny\n", terminal=True, expected=1)
        self.assertIn("Verified the Fedora 45 signing key", err)
        self.assertIn("stale", err)
        self.assertFalse((self.home / "approved").exists())
        self.assertIn("without a stored RPM cookie", self.invoke(expected=1)[1])

    def test_postpone_and_resume(self):
        out, err, calls = self.invoke(answers="y\nn\n", terminal=True)
        self.assertNotIn("cannot safely resume", err)
        self.assertIn("postponed", out)
        self.assertNotIn("dnf --setopt=assumeyes=False --setopt=defaultyes=False offline reboot", calls)
        out, _, calls = self.invoke("DF_RC=1", answers="y\ny\n", terminal=True)
        self.assertIn("scheduled the verified upgrade", out)
        self.assertFalse(any(c.startswith(("repositories", "df ")) or "download --releasever" in c for c in calls))

    def test_old_state_cannot_resume(self):
        setup = self.key_download(1, target=43)
        # Approve the expired intermediate release and preparation, then postpone.
        out, err, _ = self.invoke(setup, answers="y\ny\n\n", terminal=True)
        self.assertIn("postponed", out)
        self.assertIn("Verified the Fedora 43 signing key", err)
        self.assertLess(err.index("cannot safely resume"), err.index("Restart now and install Fedora 43?"))
        self.assertLess(err.index("manual recovery may be necessary"), err.index("Restart now"))
        _, err, calls = self.invoke(setup, answers="y\n", expected=1)
        self.assertIn("without a stored RPM cookie", err)
        self.assertNotIn("sudo dnf offline reboot", err)
        self.assertFalse(any("clean" in c or "--releasever=" in c for c in calls))

    def test_ordinary_update_stales_prepared_work(self):
        self.transaction(existing=True, cookie="initial")
        _, _, calls = self.invoke(args="--yes")
        self.assertFalse(any("offline" in c or "repositories" in c for c in calls))
        _, err, calls = self.invoke(answers="y\n", expected=1)
        self.assertIn("stale", err)
        self.assertNotIn("dnf --setopt=assumeyes=False --setopt=defaultyes=False offline reboot", calls)

    def test_conflicting_offline_work(self):
        for opts in (dict(status="ready"), dict(status="download-incomplete"), dict(target=46), dict(version=3)):
            self.transaction(existing=True, cookie="initial", **opts)
            _, err, calls = self.invoke(expected=1)
            self.assertIn("inspect", err.lower())
            self.assertFalse(any(c.startswith("repositories") or "--setopt" in c for c in calls))
        self.transaction(existing=True, cookie="initial")
        (self.home / "etc-update").symlink_to("missing")
        self.assertIn("scheduled", self.invoke(expected=1)[1])

    def test_readiness_errors(self):
        for setup in ("CAP_RC=1", "FW_JSON_SUPPORTED=0", "HAVE_FWUPD=0", "FW_REBOOT_RC=1", "DNF_HELP_RC=1",
                      "DNF_REBOOT_RC=1", "DF_RC=1", "upgrade_terminal() { return 1; }",
                      'FW_DEVICES_JSON=\'{"Devices":[{"UpdateState":4,"Flags":["needs-shutdown"]}]}\''):
            _, err, calls = self.invoke(setup, answers="y\ny\n", expected=1)
            self.assertIn("No packages were changed", err)
            self.assertFalse(any(c.startswith("repositories") or "--setopt" in c for c in calls))
        self.write("power/AC/online", "0")
        self.assertIn("external power", self.invoke(expected=1)[1])
        shutil.rmtree(self.home / "power/BAT0")
        self.assertIn("external power", self.invoke(expected=1)[1])
        self.write("chassis", "3")
        self.assertIn("cancelled", self.invoke(answers="n\n")[0])

    def test_consent(self):
        for args in ("n\n", "\n", "no\n", ""):
            _, err, calls = self.invoke(answers=args, expected=0 if args else 1)
            self.assertFalse(any("--setopt" in c for c in calls))
            if not args:
                self.assertIn("No input", err)
        for released in ("2026-12-14", None):
            self.feeds(released=released)
            for answers in ("\n", "yes\nno\n"):
                _, _, calls = self.invoke(answers=answers)
                self.assertFalse(any("--setopt" in c for c in calls))
        self.assertIn("cancelled", self.invoke("RELEASE=42", answers="n\n")[0])

    def test_failures_stop_before_reboot(self):
        for setup, expected in (("DNF_RC=1", 1), ("CHECK_RC=100", 1), ("CHECK_RC=4", 1),
                                ("AFTER_REBOOT_RC=1", 1), ("DOWNLOAD_RC=1", 1), ("DOWNLOAD_RC=130", 130)):
            _, err, calls = self.invoke(setup, answers="y\ny\n", expected=expected)
            self.assertIn("may have changed", err)
            self.assertNotIn("dnf --setopt=assumeyes=False --setopt=defaultyes=False offline reboot", calls)
            if "DOWNLOAD" not in setup:
                self.assertFalse(any("download --releasever" in c for c in calls))
        self.assertIn("Update summary", self.invoke(args="--yes")[0])

    def test_reboot_rechecks(self):
        self.transaction(existing=True, cookie="initial")
        for change in ("echo 0 > power/AC/online", "echo other > cookie", "echo replaced > downloads/packages/example.rpm"):
            _, _, calls = self.invoke("upgrade_consent() { " + change + "; }", expected=1)
            self.assertNotIn("dnf --setopt=assumeyes=False --setopt=defaultyes=False offline reboot", calls)
            self.write("power/AC/online", "1")
            self.write("cookie", "initial")
        self.transaction(existing=True, cookie="initial")
        self.write("native", "failure")
        self.assertIn("reboot request failed", self.invoke(answers="y\ny\n", terminal=True, expected=1)[1])
        self.write("native", "")
        self.assertIn("did not schedule", self.invoke(answers="y\nn\n", terminal=True)[0])

    def test_external_updater_and_missing_files(self):
        self.write("packagekit/prepared-update", "other work")
        self.assertIn("PackageKit", self.invoke(expected=1)[1])
        self.assertIn("Update summary", self.invoke(args="--yes")[0])
        (self.home / "packagekit/prepared-update").unlink()
        self.transaction(existing=True)
        for missing in ("packages/example.rpm", "transaction.json", "offline-transaction-state.toml"):
            self.transaction(existing=True)
            ((self.home / "downloads" if missing.startswith("packages/") else self.home / "offline") / missing).unlink()
            _, err, calls = self.invoke(answers="yes\n", expected=1)
            self.assertIn("Cannot verify offline work", err)
            self.assertFalse(any("--setopt" in c for c in calls))

    def test_verified_current_and_unverified_target(self):
        out, _, calls = self.invoke("RELEASE=45")
        self.assertIn("latest verified stable", out)
        self.assertFalse(any(c.startswith("repositories") or "--setopt" in c for c in calls))
        self.write("fedoraproject.org", "invalid")
        _, err, calls = self.invoke(answers="yes\n", expected=1)
        self.assertIn("Cannot verify stable releases", err)
        self.assertFalse(any(c.startswith("repositories") or "--setopt" in c for c in calls))

    def test_advisory_missing_dependencies_closed_output_and_custom_user(self):
        for tool in ("python3", "timeout"):
            path = self.home / "bin" / tool
            path.unlink()
            try:
                out, err, _ = self.invoke("HAVE_PYTHON=0", "--yes")
                self.assertIn("without detected failures", out)
                self.assertIn("postponed", err)
            finally:
                path.symlink_to(shutil.which(tool))
        for status in (0, 1):
            out, _, _ = self.invoke(f"DNF_RC={status}", expected=status, command="main --yes 2>&-")
            self.assertEqual(out.count("==> Update summary"), 1)
        setup = """
SUDO_USER=alice
id() { echo 987654; }
getent() { echo alice:x:987654:987654::/home/alice:/bin/bash; }
runuser() { printf 'runuser %s\\n' "$*" >> "$TRACE"; }
"""
        args = "--yes --user-flatpak-dir '/custom path'"
        out, _, calls = self.invoke(setup + "\nrun_advisory() { :; }", args)
        result = self.invoke(setup + "\nrelease_info() { exit 77; }", args)
        self.assertEqual((out, calls), (result[0], result[2]))
        self.assertIn("FLATPAK_USER_DIR=/custom path", str(calls))

    def test_lost_input_and_signal_after_download(self):
        _, err, calls = self.invoke(answers="y\n", expected=1)
        self.assertIn("No input received", err)
        self.assertIn("offline download may remain", err)
        self.assertNotIn("dnf --setopt=assumeyes=False --setopt=defaultyes=False offline reboot", calls)
        for signal, code in (("INT", 130), ("TERM", 143)):
            _, err, calls = self.invoke('upgrade_consent() { kill -' + signal + ' "$BASHPID"; }',
                                        expected=code)
            self.assertIn("interrupted", err)
            self.assertNotIn("dnf --setopt=assumeyes=False --setopt=defaultyes=False offline reboot", calls)

    def test_real_argument_and_platform_guards_in_fixture(self):
        source = self.script.read_text().replace("/etc/os-release", str(self.home / "os-release"))
        source = source.replace("/run/ostree-booted", str(self.home / "ostree-booted"))
        source = source.replace('${EUID:-$(id -u)}', '1000')
        self.script.write_text(source)
        self.write("os-release", "ID=fedora\n")
        prefix = 'source "$1"\nrpm() { echo 44; }\n'
        command = prefix + "main --system-upgrade"
        self.assertIn("run as root", self.invoke(command=command, expected=1)[1])
        self.assertIn("local candidate", self.invoke(command=command + " --dry-run")[0])
        piped = prefix + 'require_root_unless_dry_run() { :; }\nmain --system-upgrade'
        self.assertIn("terminal", self.invoke(command=piped, answers="yes\n", expected=1)[1])
        self.write("ostree-booted", "")
        self.assertIn("Atomic", self.invoke(command=command + " --dry-run", expected=1)[1])
        self.assertFalse((self.home / "requests").exists())

    def test_upgrade_lock_failure_then_ordinary_run(self):
        lock = 'acquire_lock() { exec 9>lock; flock -n 9 || die "lock busy"; }'
        self.invoke(lock + "\nCAP_RC=1", expected=1)
        self.invoke(lock, args="--yes")
        _, err, calls = self.invoke(lock + "\nexec 8>lock; flock -n 8", expected=1)
        self.assertIn("lock busy", err)
        self.assertFalse(calls)


if __name__ == "__main__":
    unittest.main()
