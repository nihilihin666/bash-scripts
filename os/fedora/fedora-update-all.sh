#!/usr/bin/env bash
set -euo pipefail

# Fedora update helper
# - Updates Fedora packages with dnf
# - Updates Flatpak apps/runtimes if Flatpak is installed and remotes exist
# - Updates Snap packages if snap is installed
# - Updates firmware last with fwupdmgr if installed, without prompting to reboot
# - Summarizes failures and package/firmware restart requirements
# - Advises on releases. Only --system-upgrade can stage and request a reboot.
#
# Run with: sudo bash ./bash-scripts/os/fedora/fedora-update-all.sh

SYSTEM_UPGRADE=0
SYSTEM_UPGRADE_WAIT_DAYS=42
FEDORA_VERSION=""
DRY_RUN=0
ASSUME_YES=0
SKIP_REBOOT_CHECK=0
USER_FLATPAK_DIR=""
LOCK_FILE="/run/lock/fedora-update-all.lock"
MIN_FREE_PERCENT=10
MIN_FREE_GB=10
FAILED_OPERATIONS=()
DECLINED_UPDATES=()
REBOOT_MESSAGE=""
RUN_COMPLETE=0
RUN_INTERRUPTED=0
STOPPED_AFTER_DNF=0
RESTART_CHECKS_COMPLETE=0

usage() {
  cat <<HELP
Update Fedora packages, Flatpak and Snap apps, and firmware; report restart needs.
Updates require at least ${MIN_FREE_PERCENT}% and ${MIN_FREE_GB} GB available on / (1 GB = 1,000,000,000 bytes).

Usage: $0 [--dry-run] [--yes] [--skip-reboot-check] [--user-flatpak-dir PATH]
       $0 --system-upgrade [--dry-run]

Ordinary updates never restart the computer. After the summary, check release
availability online and recommend the next release after $SYSTEM_UPGRADE_WAIT_DAYS days.
  --system-upgrade         Interactive DNF5 upgrade by one release. Requires root,
                           a terminal, external laptop power and verified checks.
                           Confirm preparation and offline reboot separately.
                           Early or unknown-age upgrades need extra consent.
                           Only --dry-run can be combined with this option.
                           Needs Python 3.11+, python3-rpm, rpmkeys, timeout,
                           fwupdmgr, DNF5 needs-restarting and repoquery.
                           Verify both releases, signed RPMs and staged work.
                           During download, only a verified Fedora target key
                           import may change the RPM database. Older DNF5
                           downloads cannot be resumed by a later run.
                           Answer DNF's final terminal prompt with y or n.
                           State and power are rechecked before forwarding y.
                           No Flatpak, Snap or firmware installations.

Options:
  --dry-run                Show the update plan without running updates.
  -y, --yes                Accept installation prompts.
  --skip-reboot-check      Skip package and firmware restart checks.
                           Some firmware updates require a full shutdown and
                           power-on. Follow the device-specific instructions.
  --user-flatpak-dir PATH  Use an absolute personal Flatpak installation path
                           for the non-root user invoking sudo. Requires sudo;
                           applies only to that user's Flatpak commands.
  -h, --help               Show this help.

Example:
  sudo bash "$0" --user-flatpak-dir /mnt/alice-data/flatpak
HELP
}

die() {
  echo "Error: $*" >&2
  exit 1
}

parse_args() {
  local arg
  while [[ "$#" -gt 0 ]]; do
    arg="$1"
    case "$arg" in
      --system-upgrade) SYSTEM_UPGRADE=1 ;;
      --dry-run) DRY_RUN=1 ;;
      -y|--yes) ASSUME_YES=1 ;;
      --skip-reboot-check) SKIP_REBOOT_CHECK=1 ;;
      --user-flatpak-dir)
        [[ "$#" -ge 2 ]] || die "--user-flatpak-dir requires an absolute path."
        USER_FLATPAK_DIR="$2"
        [[ "$USER_FLATPAK_DIR" == /* ]] || die "--user-flatpak-dir requires an absolute path."
        shift
        ;;
      -h|--help) usage; exit 0 ;;
      *) die "unknown argument: $arg" ;;
    esac
    shift
  done
  if (( SYSTEM_UPGRADE )) && { (( ASSUME_YES || SKIP_REBOOT_CHECK )) || [[ -n "$USER_FLATPAK_DIR" ]]; }; then
    die "--system-upgrade conflicts with -y, --yes, --skip-reboot-check and --user-flatpak-dir. Only --dry-run is allowed."
  fi
}

require_fedora() {
  local fedora_version
  if [[ ! -r /etc/os-release ]]; then
    echo "Cannot verify Fedora: /etc/os-release is unavailable." >&2
    exit 1
  fi
  # shellcheck disable=SC1091
  . /etc/os-release
  if [[ "${ID:-}" != "fedora" ]]; then
    echo "This script supports Fedora only. Detected: ${PRETTY_NAME:-unknown}" >&2
    exit 1
  fi
  if [[ -e /run/ostree-booted ]]; then
    die "this script uses DNF and does not support Fedora Atomic desktops; use the system's atomic update mechanism."
  fi
  fedora_version="$(rpm -E %fedora 2>/dev/null || true)"
  [[ "$fedora_version" =~ ^[0-9]+$ ]] || { echo "Could not determine the Fedora release." >&2; exit 1; }
  FEDORA_VERSION="$fedora_version"
}

require_root_unless_dry_run() {
  if [[ "$DRY_RUN" -ne 1 && ${EUID:-$(id -u)} -ne 0 ]]; then
    die "run as root: sudo bash $0"
  fi
}

acquire_lock() {
  command -v flock >/dev/null 2>&1 || die "flock is required (provided by util-linux)."
  exec 9>"$LOCK_FILE"
  flock -n 9 || die "another Fedora update process is already running."
}

log() {
  echo
  echo "==> $*"
}

warn() {
  echo "[WARN] $*" >&2
}

check_disk_space() {
  local output total available percent_bytes minimum_bytes missing space
  local size_row='^[[:blank:]]*([1-9][0-9]*)[[:blank:]]+(0|-?[1-9][0-9]*)[[:blank:]]*$'
  local unreadable="Update stopped: could not verify available space on /. Check 'df -h /' and rerun."

  if ! output="$(LC_ALL=C df -B1 --output=size,avail -- /)" ||
      [[ "$output" != *$'\n'* || ! "${output#*$'\n'}" =~ $size_row ]]; then
    warn "$unreadable"
    return 1
  fi
  total="${BASH_REMATCH[1]}"
  available="${BASH_REMATCH[2]}"
  # Require values representable as Bash integers before doing arithmetic.
  if [[ "$total" != "$((total))" || "$available" != "$((available))" ]] ||
      (( available > total )); then
    warn "$unreadable"
    return 1
  fi
  if (( available < 0 )); then
    available=0
  fi

  # Round the required byte count up without multiplying the full capacity.
  percent_bytes=$((total / 100))
  percent_bytes=$((percent_bytes * MIN_FREE_PERCENT + (total % 100 * MIN_FREE_PERCENT + 99) / 100))
  minimum_bytes=$((MIN_FREE_GB * 1000000000))
  if (( available >= percent_bytes && available >= minimum_bytes )); then
    return 0
  fi

  if (( available >= percent_bytes )); then
    missing="the ${MIN_FREE_GB} GB minimum"
  elif (( available >= minimum_bytes )); then
    missing="the ${MIN_FREE_PERCENT}% minimum"
  else
    missing="both minimums (${MIN_FREE_PERCENT}% and ${MIN_FREE_GB} GB)"
  fi
  space="$(LC_ALL=C awk -v available="$available" -v total="$total" 'BEGIN {
    printf "%.2f GB (%.2f%%)", int(available / 10000000) / 100, int(available / total * 10000) / 100
  }')" || space="$available bytes"
  warn "Update stopped: / has $space available, below $missing. Free space on / and rerun."
  return 1
}

record_failure() {
  case "${2:-0}" in
    130) abort_run INT 130 ;;
    143) abort_run TERM 143 ;;
  esac
  FAILED_OPERATIONS+=("$1")
  warn "$1"
}

abort_run() {
  if (( SYSTEM_UPGRADE )); then
    exit "$2"
  fi
  trap - INT TERM
  RUN_INTERRUPTED=1
  FAILED_OPERATIONS+=("Update run interrupted by $1; remaining stages were not attempted.")
  REBOOT_MESSAGE="Restart requirements were not checked after interruption; review the last operation before restarting."
  exit "$2"
}

# EXIT is the single summary path, including errexit and signal termination.
finalize_run() {
  local status="$1"
  trap - EXIT INT TERM
  set +e
  if [[ "$RUN_COMPLETE" -ne 1 && "$RUN_INTERRUPTED" -ne 1 ]]; then
    FAILED_OPERATIONS+=("Update run exited unexpectedly (exit $status); remaining stages were not attempted.")
    [[ "$status" -ne 0 ]] || status=1
  fi
  if [[ "$RESTART_CHECKS_COMPLETE" -ne 1 && -z "$REBOOT_MESSAGE" ]]; then
    REBOOT_MESSAGE="Restart requirements were not fully checked because the update run ended early."
  fi
  print_summary "$STOPPED_AFTER_DNF"
  if (( RUN_COMPLETE && ! RUN_INTERRUPTED )); then
    local advisory
    if advisory="$(run_advisory "$status" 9>&- </dev/null 2>&1)"; then
      if [[ -n "$advisory" ]]; then
        (printf '%s\n' "$advisory" >&2)
      fi
    else
      (warn "Could not verify Fedora release information. Recommendation postponed.")
    fi
  fi
  exit "$status"
}

record_declined_update() {
  DECLINED_UPDATES+=("$1")
  log "Skipped $1 by user choice"
}

print_summary() {
  local stopped="${1:-0}"
  log "Update summary"
  if [[ "$stopped" -eq 1 ]]; then
    if [[ "$SKIP_REBOOT_CHECK" -eq 1 ]]; then
      echo "Update run stopped after DNF failed; later update stages were not attempted."
    else
      echo "Update run stopped after DNF failed; later stages were not attempted (restart checks were still attempted)."
    fi
  fi
  if [[ "${#FAILED_OPERATIONS[@]}" -gt 0 ]]; then
    printf 'Update run had %s failed operation(s):\n' "${#FAILED_OPERATIONS[@]}"
    printf '  - %s\n' "${FAILED_OPERATIONS[@]}"
  else
    echo "Update run completed without detected failures."
  fi
  if [[ "${#DECLINED_UPDATES[@]}" -gt 0 ]]; then
    echo "Updates declined by user:"
    printf '  - %s\n' "${DECLINED_UPDATES[@]}"
  fi
  if [[ -n "$REBOOT_MESSAGE" ]]; then
    printf '%s\n' "$REBOOT_MESSAGE"
  fi
}

# fwupd status 2 means a successful command with nothing to do, not a failure.
run_fwupd_step() {
  local label="$1" rc=0
  shift
  fwupdmgr "$@" || rc=$?
  case "$rc" in
    0) ;;
    2) log "$label: nothing to do" ;;
    *) record_failure "$label (exit $rc)" "$rc" ;;
  esac
}

ask_yes_no() {
  local prompt="$1"
  local default="${2:-N}"
  local reply=""

  while true; do
    if [[ "$default" == "Y" ]]; then
      if ! read -r -p "$prompt [Y/n]: " reply; then
        warn "No answer received; skipping this update. Use --yes to accept updates without input."
        return 1
      fi
      reply="${reply:-Y}"
    else
      if ! read -r -p "$prompt [y/N]: " reply; then
        warn "No answer received; skipping this update. Use --yes to accept updates without input."
        return 1
      fi
      reply="${reply:-N}"
    fi

    case "$reply" in
      Y|y) return 0 ;;
      N|n) return 1 ;;
      *) echo "Enter y or n." ;;
    esac
  done
}

has_cmd() {
  command -v "$1" >/dev/null 2>&1
}

update_dnf() {
  log "Updating Fedora packages with dnf"
  if [[ "$ASSUME_YES" -eq 1 ]]; then
    dnf upgrade --refresh -y
  else
    dnf upgrade --refresh
  fi
}

update_fwupd_if_installed() {
  if ! has_cmd fwupdmgr; then
    log "fwupdmgr not installed; skipping firmware update check"
    return
  fi

  log "Refreshing firmware metadata"
  local -a firmware_options=()
  if [[ "$ASSUME_YES" -eq 1 ]]; then
    firmware_options+=(--assume-yes)
  fi
  run_fwupd_step "Firmware metadata refresh" refresh --force "${firmware_options[@]}"

  log "Checking for firmware updates"
  local fwupd_output fwupd_rc=0
  fwupd_output="$(LC_ALL=C fwupdmgr get-updates 2>&1)" || fwupd_rc=$?
  echo "$fwupd_output"

  # fwupdmgr uses exit status 2 for a successful query with nothing to do.
  if [[ "$fwupd_rc" -eq 2 ]]; then
    log "No firmware updates available"
    return
  fi

  if [[ "$fwupd_rc" -ne 0 ]]; then
    record_failure "Firmware update query (exit $fwupd_rc); skipping firmware installation." "$fwupd_rc"
    return
  fi

  if [[ "$ASSUME_YES" -eq 1 ]] || ask_yes_no "Apply available firmware updates now" "N"; then
    log "Applying firmware updates"
    run_fwupd_step "Firmware installation" update --no-reboot-check "${firmware_options[@]}"
  else
    record_declined_update "firmware installation"
  fi
}

update_flatpak_scope() {
  local label="$1"
  shift
  local flatpak_cmd=("$@")
  local remotes rc=0
  remotes="$("${flatpak_cmd[@]}" remotes --columns=name)" || rc=$?
  if [[ "$rc" -ne 0 ]]; then
    echo "$remotes"
    record_failure "${label} Flatpak remote query (exit $rc); skipping this scope." "$rc"
    return
  fi
  if [[ -z "${remotes//[[:space:]]/}" ]]; then
    log "No ${label} Flatpak remotes configured; skipping"
    return
  fi

  log "Checking ${label} Flatpak updates"
  local flatpak_updates
  # Include extensions, other architectures and end-of-life refs/rebases. Keep
  # diagnostics on stderr so a warning cannot masquerade as an available update.
  flatpak_updates="$("${flatpak_cmd[@]}" remote-ls --updates --all --columns=ref)" || rc=$?
  if [[ "$rc" -ne 0 ]]; then
    echo "$flatpak_updates"
    record_failure "${label} Flatpak update query (exit $rc); skipping this scope." "$rc"
    return
  fi

  if [[ -z "${flatpak_updates//[[:space:]]/}" ]]; then
    log "No ${label} Flatpak updates available"
    return
  fi

  echo "$flatpak_updates"

  if [[ "$ASSUME_YES" -eq 1 ]] || ask_yes_no "Install ${label} Flatpak updates now" "Y"; then
    log "Installing ${label} Flatpak updates"
    "${flatpak_cmd[@]}" update -y || rc=$?
    if [[ "$rc" -ne 0 ]]; then
      record_failure "${label} Flatpak installation (exit $rc)" "$rc"
    fi
  else
    record_declined_update "${label} Flatpak updates"
  fi
}

update_flatpak_if_installed() {
  if ! has_cmd flatpak; then
    log "Flatpak not installed; skipping Flatpak updates"
    return
  fi

  update_flatpak_scope "system" flatpak --system

  if [[ -n "${SUDO_USER:-}" && "${SUDO_USER}" != "root" ]] && id "$SUDO_USER" >/dev/null 2>&1; then
    local user_home user_id runtime_dir
    local -a user_env
    if ! user_home="$(getent passwd "$SUDO_USER" | cut -d: -f6)" \
        || [[ -z "$user_home" ]] || ! user_id="$(id -u "$SUDO_USER")"; then
      record_failure "User ($SUDO_USER) Flatpak environment lookup; skipping this scope."
      return
    fi
    runtime_dir="/run/user/$user_id"
    # Do not reuse root's Flatpak paths or session bus when changing user.
    user_env=(-u XDG_DATA_HOME -u XDG_CONFIG_HOME -u XDG_CACHE_HOME
      -u FLATPAK_USER_DIR -u XDG_RUNTIME_DIR -u DBUS_SESSION_BUS_ADDRESS
      HOME="$user_home")
    if [[ -n "$USER_FLATPAK_DIR" ]]; then
      user_env+=(FLATPAK_USER_DIR="$USER_FLATPAK_DIR")
    fi
    if [[ -d "$runtime_dir" && "$(stat -c %u "$runtime_dir" 2>/dev/null || true)" == "$user_id" ]]; then
      user_env+=(XDG_RUNTIME_DIR="$runtime_dir")
    fi
    update_flatpak_scope "user ($SUDO_USER)" \
      runuser -u "$SUDO_USER" -- env "${user_env[@]}" flatpak --user
  fi
}

update_snap_if_installed() {
  if ! has_cmd snap; then
    log "snap not installed; skipping Snap updates"
    return
  fi

  log "Checking Snap updates"
  local snap_updates rc=0
  snap_updates="$(LC_ALL=C snap refresh --list 2>&1)" || rc=$?
  if [[ "$rc" -ne 0 ]]; then
    echo "$snap_updates"
    record_failure "Snap update query (exit $rc); skipping Snap refresh." "$rc"
    return
  fi
  echo "$snap_updates"

  if grep -qiE 'All snaps up to date|No updates available' <<< "$snap_updates"; then
    log "No Snap updates available"
    return
  fi

  if [[ "$ASSUME_YES" -eq 1 ]] || ask_yes_no "Install Snap updates now" "Y"; then
    log "Installing Snap updates"
    snap refresh || rc=$?
    if [[ "$rc" -ne 0 ]]; then
      record_failure "Snap installation (exit $rc)" "$rc"
    fi
  else
    record_declined_update "Snap updates"
  fi
}

# Older fwupd check-reboot-needed implementations confuse a device capability
# with a pending update (https://github.com/fwupd/fwupd/issues/9720).
# Read the actual update state, and preserve the distinction between shutdown
# and reboot. Python is optional: without a JSON parser the check stays unknown.
parse_firmware_restart_state() {
  python3 -c '
import json
import sys

try:
    document = json.load(sys.stdin)
    if not isinstance(document, dict):
        raise ValueError("firmware response is not an object")
    devices = document["Devices"]
    if not isinstance(devices, list):
        raise ValueError("Devices is not an array")
    result = "not-needed"
    for device in devices:
        if not isinstance(device, dict):
            raise ValueError("invalid device entry")
        # fwupd omits UNKNOWN update states and empty flags in JSON.
        state = device.get("UpdateState", 0)
        flags = device.get("Flags", [])
        if type(state) is not int or state not in range(6):
            raise ValueError("unknown firmware update state")
        if not isinstance(flags, list) or not all(isinstance(f, str) for f in flags):
            raise ValueError("invalid device flags")
        # FwupdUpdateState: 1 = pending (offline), 4 = needs-reboot.
        # needs-reboot/needs-shutdown flags alone only describe capabilities.
        if state in (1, 4):
            if "needs-shutdown" in flags:
                result = "shutdown"
            elif result != "shutdown":
                result = "needed"
    print(result)
except (ValueError, KeyError, TypeError) as error:
    print("Could not parse firmware restart state: " + str(error), file=sys.stderr)
    sys.exit(1)
'
}

check_restart_requirements() {
  if [[ "$SKIP_REBOOT_CHECK" -eq 1 ]]; then
    DNF_RESTART=skipped
    FW_RESTART=skipped
    REBOOT_MESSAGE="Package and firmware restart checks were skipped (--skip-reboot-check)."
    return
  fi

  log "Checking package and firmware restart requirements"
  local dnf_state=unknown firmware_state=unknown rc=0 output help_output
  if dnf needs-restarting --help >/dev/null 2>&1; then
    output="$(dnf needs-restarting --reboothint 2>&1)" || rc=$?
    case "$rc" in
      0) dnf_state=not-needed ;;
      1) dnf_state=needed ;;
      *)
        printf '%s\n' "$output"
        record_failure "DNF reboot check (exit $rc)" "$rc"
        ;;
    esac
  else
    rc=$?
    case "$rc" in
      130) abort_run INT 130 ;;
      143) abort_run TERM 143 ;;
    esac
    log "DNF needs-restarting unavailable; package restart requirements are unknown"
  fi

  # Check capabilities using help, without contacting devices or offering a reboot.
  if ! has_cmd fwupdmgr; then
    log "fwupdmgr not installed; firmware restart requirements are unknown"
  elif ! has_cmd python3; then
    log "python3 not installed; firmware restart requirements are unknown"
  elif help_output="$(LC_ALL=C fwupdmgr --help 2>&1)"; then
    if grep -q -- '--json' <<< "$help_output"; then
      rc=0
      output="$(fwupdmgr get-devices --json)" || rc=$?
      case "$rc" in
        0)
          if firmware_state="$(parse_firmware_restart_state <<< "$output")"; then
            :
          else
            rc=$?
            firmware_state=unknown
            record_failure "Firmware reboot check returned invalid device data" "$rc"
          fi
          ;;
        2)
          # An offline upgrade requires positive evidence from device data.
          if (( SYSTEM_UPGRADE )); then
            log "fwupdmgr returned no device data. Firmware restart requirements are unknown."
          else
            firmware_state=not-needed
          fi
          ;;
        *)
          printf '%s\n' "$output"
          record_failure "Firmware reboot check (exit $rc)" "$rc"
          ;;
      esac
    else
      log "fwupdmgr lacks a noninteractive reboot check; firmware restart requirements are unknown"
    fi
  else
    rc=$?
    printf '%s\n' "$help_output"
    record_failure "Firmware reboot-check capability query (exit $rc)" "$rc"
  fi

  DNF_RESTART="$dnf_state"
  FW_RESTART="$firmware_state"
  REBOOT_MESSAGE=""
  if [[ "$firmware_state" == shutdown ]]; then
    REBOOT_MESSAGE="Firmware updates require a full shutdown and power-on; follow the device-specific firmware instructions."
    if [[ "$dnf_state" == needed ]]; then
      REBOOT_MESSAGE+=$'\nPackage updates also require a restart; a full shutdown and power-on will cover both.'
    fi
  elif [[ "$dnf_state" == needed ]]; then
    REBOOT_MESSAGE="A reboot is recommended for package updates."
  fi
  if [[ "$firmware_state" == needed ]]; then
    REBOOT_MESSAGE+="${REBOOT_MESSAGE:+$'\n'}A reboot is required to complete pending firmware updates; follow the device-specific firmware instructions."
  fi
  if [[ "$dnf_state" == unknown || "$firmware_state" == unknown ]]; then
    REBOOT_MESSAGE+="${REBOOT_MESSAGE:+$'\n'}Restart requirements could not be fully determined; review any unavailable or failed checks above."
  elif [[ -z "$REBOOT_MESSAGE" ]]; then
    REBOOT_MESSAGE="No reboot or shutdown is currently recommended by the package and firmware checks."
  fi
}

# One worker for advisory and upgrade decisions. Only fixed tokens and validated
# decimal numbers/dates cross the boundary from JSON to Bash.
release_info() {
  unset SSL_CERT_FILE SSL_CERT_DIR SSLKEYLOGFILE
  python3 -I -B - "$1" "$SYSTEM_UPGRADE_WAIT_DAYS" <<'PY'
import datetime as dt
import http.client
import json
import re
import sys

def fetch(host, path):
    conn = http.client.HTTPSConnection(host, timeout=2)
    try:
        conn.request("GET", path, headers={"Accept": "application/json"})
        response = conn.getresponse()
        if response.status != 200:
            raise ValueError()
        data = response.read(1048577)
        if len(data) > 1048576:
            raise ValueError()
        return json.loads(data)
    finally:
        conn.close()

def stable_versions(records):
    if not isinstance(records, list):
        raise ValueError()
    versions = set()
    for entry in records:
        version = entry["version"]
        if not isinstance(version, str):
            raise ValueError()
        if not re.fullmatch(r"[1-9][0-9]{0,3}", version):
            continue
        # Use the image path only as a product/channel discriminator.
        if (isinstance(entry["variant"], str) and entry["variant"] and
                re.match(r"https://download\.fedoraproject\.org/pub/fedora(?:/linux|-secondary)"
                         rf"/releases/{version}/", entry["link"])):
            versions.add(int(version))
    if not versions:
        raise ValueError()
    return versions

def date(value):
    if isinstance(value, str) and re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
        try:
            return dt.date.fromisoformat(value)
        except ValueError:
            pass
    return None

def lifecycle(records, version, today):
    rows = [r for r in records if r.get("name") == str(version)]
    dates = {date(r.get("releaseDate")) for r in rows}
    released = dates.pop() if len(dates) == 1 else None
    if released and released > today:
        released = None
    ends = {date(r.get("eolFrom")) for r in rows}
    end = ends.pop() if len(ends) == 1 else None
    support = "unknown"
    if end and (not released or end > released):
        expired = today >= end
        if all(r.get("isEol", expired) is expired for r in rows):
            support = "expired" if expired else "supported"
    return released, support

def decide(installed, wait, today):
    versions = stable_versions(fetch("fedoraproject.org", "/releases.json"))
    target = installed + 1
    latest = max(versions)
    status = "current" if installed == latest else "gap"
    if installed > latest:
        status = "stale"
    if target in versions:
        status = "unknown"
    current = following = "unknown"
    released = None
    try:
        product = fetch("endoflife.date", "/api/v1/products/fedora/")["result"]
        rows = product["releases"]
        if product["name"] != "fedora" or not isinstance(rows, list):
            raise ValueError()
        _, current = lifecycle(rows, installed, today)
        released, following = lifecycle(rows, target, today)
        # Lifecycle data may disprove freshness, never establish availability.
        newer = any(isinstance(row, dict) and isinstance(row.get("name"), str)
                    and re.fullmatch(r"[1-9][0-9]{0,3}", row["name"])
                    and int(row["name"]) > latest
                    and (date(row.get("releaseDate")) or dt.date.max) <= today for row in rows)
        if newer or (status == "current" and current == "expired"):
            status = "stale"
    except Exception:
        pass
    if status == "unknown" and released:
        due = released + dt.timedelta(days=wait)
        remaining = max(0, (due - today).days)
        return ("early" if remaining else "eligible", latest, current, following, released, due, remaining)
    return status, latest, current, following, "-", "-", 0

try:
    today = dt.datetime.now(dt.timezone.utc).date()
    print(*decide(int(sys.argv[1]), int(sys.argv[2]), today))
except Exception:
    sys.exit(1)
PY
}

release_advisory() {
  local installed="$1" previous="$2" package="$3" firmware="$4" script="$5"
  local result state latest current following released due remaining path command
  [[ "$installed" =~ ^[1-9][0-9]{0,3}$ ]] || return 1
  local target=$((installed + 1))
  result="$(release_info "$installed")" || return 1
  read -r state latest current following released due remaining <<< "$result"
  if [[ "$current" == expired ]]; then
    warn "Fedora $installed is unsupported and no longer receives security fixes."
  fi
  case "$state" in
    current)
      if [[ "$current" == unknown ]]; then
        warn "Could not verify Fedora $installed support status."
      fi
      return 0 ;;
    gap|stale) warn "Fedora release information is incomplete or stale. Cannot verify Fedora $target. Recommendation postponed."; return ;;
    unknown) warn "Fedora $target is available but its age is unknown. Recommendation postponed."; return ;;
    early)
      local days=days
      if [[ "$remaining" == 1 ]]; then days=day; fi
      warn "Fedora $target was released on $released. Wait another $remaining $days until $due. Keep installing regular updates."
      return ;;
    eligible) warn "Fedora $installed is installed. Next: Fedora $target. Latest stable: Fedora $latest." ;;
    *) return 1 ;;
  esac
  if [[ "$following" == expired ]]; then
    warn "Fedora $target receives no security fixes. Mirrors may be unavailable. Another manual upgrade is required."
  else
    if [[ "$following" == unknown ]]; then
      warn "Fedora $target support status is unknown."
    fi
    if (( latest > target )); then
      warn "Further releases require separate manual upgrades."
    fi
  fi
  if [[ "$previous" != 0 ]]; then
    warn "Resolve update failures and follow the restart instructions above before upgrading."
  elif [[ "$firmware" == shutdown ]]; then
    warn "Complete the required shutdown and power-on before upgrading."
  elif [[ "$package" == needed || "$firmware" == needed ]]; then
    warn "Complete the required restart before upgrading."
  else
    if [[ "$package" != not-needed || "$firmware" != not-needed ]]; then
      warn "Verify restart requirements before upgrading."
    fi
    if IFS= read -r -d '' path < <(realpath -ez -- "$script" 2>/dev/null) && [[ -f "$path" ]]; then
      printf -v command 'sudo bash %q --system-upgrade' "$path"
      warn "Recommended next step after readiness checks:"$'\n'"$command"
    fi
  fi
}

# Export functions only into a disposable worker. The deadline covers the
# shell helper too, including DNS, rendering and unexpected helper exits.
run_advisory() (
  trap - EXIT INT TERM
  set -eu
  unset BASH_ENV ENV
  export -f release_info release_advisory warn
  export SYSTEM_UPGRADE_WAIT_DAYS
  # The worker has private pipes. Even if its shell exits first, the
  # supervisor owns the deadline, closes the pipes and kills the whole group.
  timeout -s KILL 5s python3 -I -B - "${FEDORA_VERSION:-}" "$1" \
    "${DNF_RESTART:-unknown}" "${FW_RESTART:-unknown}" "${BASH_SOURCE[0]}" <<'PY'
import os
import signal
import subprocess
import sys

worker = subprocess.Popen(
    ["bash", "--noprofile", "--norc", "-c", 'set -eu; release_advisory "$@"',
     "advisory", *sys.argv[1:]], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
    stderr=subprocess.STDOUT, start_new_session=True)
try:
    output, _ = worker.communicate(timeout=4.5)
except subprocess.TimeoutExpired:
    sys.exit(1)
finally:
    try:
        os.killpg(worker.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    worker.stdout.close()
    worker.wait(timeout=0.2)
if worker.returncode:
    sys.exit(1)
sys.stdout.buffer.write(output)
PY
)

# Upgrade-only checks. Never load rpm bindings or examine DNF state from the
# ordinary updater. Keep the system paths fixed even under sudo.
upgrade_check() {
  LC_ALL=C python3 -I -B - "$@" 3<&0 <<'PY'
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import tempfile

def stop(reason):
    sys.exit("[ERROR] " + reason)

def exists(path):
    try:
        path.lstat()  # a dangling scheduling link is also a conflict
        return True
    except FileNotFoundError:
        return False

def power():
    battery = online = False
    for device in Path("/sys/class/power_supply").iterdir():
        scope = device / "scope"
        if exists(scope) and scope.read_text().strip() == "Device":
            continue
        kind = (device / "type").read_text().strip()
        if kind == "Battery":
            battery = True
        elif kind in ("Mains", "USB", "USB_C", "USB_PD", "USB_PD_DRP", "USB_DCP", "USB_CDP"):
            online |= (device / "online").read_text().strip() == "1"
    if online:
        return
    chassis = Path("/sys/class/dmi/id/chassis_type")
    if not battery and exists(chassis) and chassis.read_text().strip() in {
            "3", "4", "5", "6", "7", "13", "15", "16", "17", "23", "24", "35", "36"}:
        return
    stop("Battery operation or unknown power source. Connect AC and verify external power before retrying.")

def rpm_database():
    import rpm
    ts = rpm.TransactionSet()
    ts.openDB()
    return ts

def cookie():
    value = rpm_database().dbCookie()
    if not isinstance(value, str) or not re.fullmatch(r"[a-zA-Z0-9._:-]+", value):
        stop("Cannot read the RPM database cookie. Check python3-rpm and RPM database health.")
    return value

def target_key_instance(ts, target):
    import base64
    # Trust the installed Fedora key package, not the key's name, short ID,
    # or a file fetched by the upgrade. Check the file against its RPM digest.
    path = Path("/etc/pki/rpm-gpg") / f"RPM-GPG-KEY-fedora-{target}-primary"
    package, = ts.dbMatch("name", "fedora-gpg-keys")
    pos = package["filenames"].index(str(path))
    algorithm = {8: "sha256", 9: "sha384", 10: "sha512"}[package["filedigestalgo"]]
    if not stat.S_ISREG(path.lstat().st_mode):
        stop("Unexpected Fedora key file type. Verify fedora-gpg-keys.")
    data = path.read_bytes()
    if hashlib.new(algorithm, data).hexdigest() != package["filedigests"][pos]:
        stop("Fedora signing key differs from the installed fedora-gpg-keys package.")
    lines = data.decode("ascii").strip().splitlines()
    if (lines[0] != "-----BEGIN PGP PUBLIC KEY BLOCK-----" or
            lines[-1] != "-----END PGP PUBLIC KEY BLOCK-----"):
        stop("Unrecognized Fedora signing key file. Verify fedora-gpg-keys.")
    body = lines[lines.index("") + 1:-1]
    if body[-1].startswith("="):
        body.pop()  # Optional ASCII armor checksum. The RPM digest covers the whole file.
    expected = base64.b64decode("".join(body), validate=True)
    matches = []
    keys = ts.dbMatch("name", "gpg-pubkey")
    for header in keys:
        # RPM key records have no OS or architecture, unlike ordinary RPMs.
        if header["arch"] is not None or header["os"] is not None or len(header["pubkeys"]) != 1:
            continue
        encoded = "".join(header["pubkeys"][0].split())
        if expected and base64.b64decode(encoded, validate=True) == expected:
            matches.append(keys.instance())
    if len(matches) != 1 or matches[0] <= 0:
        stop(f"Cannot identify a unique Fedora {target} signing key import. Inspect RPM keys and package history.")
    return matches[0]

def download_cookie(before, target):
    now = cookie()
    if now == before:
        return now
    # Only here, immediately after a successful download, allow one added
    # target key. RPM 4.20 and 6 hash name-index bytes and native unsigned
    # instance numbers (rpmdbCookie). Require an exact match to BOTH native
    # cookies, omitting only the identified key instance from the old view.
    import struct
    ts = rpm_database()
    added = target_key_instance(ts, target)
    current, previous = hashlib.sha256(), hashlib.sha256()
    index = ts.dbIndex("name")
    for name in index:
        instances = [offset for offset, _ in index.instances()]
        original = instances
        if name == "gpg-pubkey":
            original = instances.copy()
            original.remove(added)
        for digest, offsets in ((current, instances), (previous, original)):
            if offsets:
                digest.update(name.encode())
                digest.update(struct.pack(f"@{len(offsets)}I", *offsets))
    if current.hexdigest() != now or previous.hexdigest() != before or cookie() != now:
        stop("RPM database change is not limited to the Fedora signing key. Inspect package history.")
    print(f"Verified the Fedora {target} signing key as the only RPM database addition.", file=sys.stderr)
    return now

def unique_fields(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        stop("Duplicate fields in offline transaction.")
    return result

def verify_packages(downloads):
    # Verify the full payload with the system keyring, then compare the
    # actual header with the exact planned name, epoch, version, release, arch.
    for offset in range(0, len(downloads), 64):
        batch = downloads[offset:offset + 64]
        paths = [str(path) for path, _ in batch]
        verification = subprocess.run(
            ["rpmkeys", "--define", "_pkgverify_level all", "--checksig", "--", *paths],
            stdin=subprocess.DEVNULL, capture_output=True)
        if verification.returncode:
            stop("Staged RPM signature or digest verification failed. Check package integrity and trusted keys.")
        headers = subprocess.run(
            ["rpm", "-qp", "--queryformat", r"%{NAME}-%{EPOCHNUM}:%{VERSION}-%{RELEASE}.%{ARCH}\n", "--", *paths],
            stdin=subprocess.DEVNULL, capture_output=True)
        if headers.returncode or headers.stdout.decode().splitlines() != [nevra for _, nevra in batch]:
            stop("Staged RPM identity differs from the transaction. Inspect the downloaded packages.")

def validate_payload(directory, folders, target, verify):
    import xml.etree.ElementTree as ET
    payload = (directory / "transaction.json").read_bytes()
    document = json.loads(payload, object_pairs_hook=unique_fields)
    if document["version"] != "1.0" or document.keys() - {"version", "rpms", "groups", "environments"}:
        stop("Unknown offline transaction format.")
    digest = hashlib.sha256(payload)
    downloads = []
    observed = {}
    release_package = False
    reasons = {"None", "Dependency", "User", "Clean", "Weak Dependency", "Group", "External User"}

    def staged_file(location, *subdirs):
        path = directory / location
        allowed = {folder / subdir for folder in folders for subdir in subdirs}
        if path.parent not in allowed or path.parent.is_symlink():
            stop("Unexpected offline file location.")
        info = path.lstat()
        if not stat.S_ISREG(info.st_mode) or not info.st_size or path in observed:
            stop("Missing, duplicate or unsafe offline file.")
        observed[path] = (info.st_dev, info.st_ino, info.st_size, info.st_ctime_ns)
        digest.update(str(observed[path]).encode())
        return path

    for collection in ("rpms", "groups", "environments"):
        items = document.get(collection, [])
        if not isinstance(items, list):
            stop("Invalid offline transaction collection.")
        for item in items:
            if not isinstance(item, dict) or any(type(v) is not str or "\0" in v for v in item.values()):
                stop("Invalid offline item fields.")
            if collection != "environments" and item.get("reason") not in reasons:
                stop("Missing or invalid DNF transaction reason.")
            action = item["action"]
            if collection != "rpms":
                if action not in ("Install", "Upgrade", "Remove") or not item["id"]:
                    stop("Invalid offline group or environment.")
                kind = collection[:-1]
                if kind == "group" and item.get("package_types") and any(
                        v.strip() not in ("mandatory", "default", "optional", "conditional")
                        for v in item["package_types"].split(",")):
                    stop("Invalid DNF group package types.")
                # DNF5 5.2.18.0 uses flat comps. 5.4.10.0 separates the two kinds.
                path = staged_file(item[kind + "_path"], "comps", f"comps/{collection}")
                xml = path.read_bytes()
                if ET.fromstring(xml).findtext(f"{kind}/id") != item["id"]:
                    stop("Offline group or environment identity mismatch.")
                digest.update(xml)
                continue
            inbound = action in ("Install", "Upgrade", "Downgrade", "Reinstall")
            if (inbound != ("package_path" in item)
                    or not inbound and action not in ("Remove", "Replaced", "Reason Change")
                    or action == "Reason Change" and item["reason"] == "Group" and not item.get("group_id")):
                stop("Invalid or incomplete offline RPM transaction.")
            match = re.fullmatch(r"([^\s/]+)-(?:([0-9]+):)?([^-:\s/]+)-([^-:\s/]+)\.([A-Za-z0-9_]+)", item["nevra"])
            if not match:
                stop("Invalid RPM name, epoch, version, release or architecture.")
            name, epoch, version, release, arch = match.groups()
            if inbound:
                path = staged_file(item["package_path"], "packages")
                downloads.append((path, f"{name}-{epoch or '0'}:{version}-{release}.{arch}"))
                if name == "fedora-release-common":
                    if version != target:
                        stop("Staged Fedora release package has the wrong version.")
                    release_package = True
    if not release_package:
        stop("No matching fedora-release-common package in the staged upgrade.")
    if verify:
        # Run expensive payload checks once before prompting. Subsequent
        # checks compare every file identity with this verified snapshot.
        verify_packages(downloads)
        for path, original in observed.items():
            info = path.lstat()
            if original != (info.st_dev, info.st_ino, info.st_size, info.st_ctime_ns):
                stop("Offline files changed during package verification.")
    return digest

def check_conflicts(requested=False):
    triggers = [Path("/system-update"), Path("/etc/system-update")]
    packagekit = Path("/var/lib/PackageKit")
    if any(exists(packagekit / name) for name in ("prepared-update", "prepared-upgrade")):
        stop("PackageKit has prepared offline work. Resolve it in the originating software updater.")
    scheduled = [p for p in triggers if exists(p)]
    if scheduled and (not requested or scheduled != [triggers[0]]):
        stop("A system update is already scheduled. Inspect /system-update and /etc/system-update first.")
    return scheduled

def offline(installed, target, phase, before):
    import tomllib
    directory = Path("/usr/lib/sysimage/libdnf5/offline")
    state = directory / "offline-transaction-state.toml"
    transaction = directory / "transaction.json"
    scheduled = check_conflicts(phase == "requested")
    folders = (directory, Path("/var/lib/dnf/offline"))
    for folder in folders:
        if folder.is_symlink() or (folder / "packages").is_symlink() or (folder / "comps").is_symlink():
            stop("Unexpected offline directory link. Inspect DNF storage.")
    if not exists(state):
        for folder in folders:
            if exists(folder) and any(not p.is_dir() or p.is_symlink() or any(p.iterdir())
                                      for p in folder.iterdir()):
                stop("Unidentified offline files exist without DNF state. Inspect the offline directories.")
        if scheduled:
            stop("Unexpected scheduled work without a matching offline transaction.")
        return "none"
    for path in (state, transaction):
        if not exists(path) or not stat.S_ISREG(path.lstat().st_mode):
            stop("Incomplete or unsafe offline transaction files.")
    data = tomllib.loads(state.read_text())["offline-transaction-state"]
    version = data["state_version"]
    if type(version) is not int or version not in (1, 2):
        stop("Unrecognized DNF5 offline state format.")
    if (data["verb"] != "system-upgrade download" or data["system_releasever"] != installed
            or data["target_releasever"] != target):
        stop("Existing offline transaction is unrelated or for a different release.")
    if (not all(isinstance(data.get(key), str) and data[key] for key in ("cachedir", "cmd_line"))
            or version == 1 and not isinstance(data.get("module_platform_id"), str)):
        stop("Missing DNF offline state fields.")
    if data["poweroff_after"] is not False:
        stop("Unexpected offline power-off request.")
    if scheduled:
        if (not scheduled[0].is_symlink()
                or scheduled[0].resolve(strict=True) != directory or data["status"] != "ready"):
            stop("Cannot confirm what DNF scheduled. Inspect the system update links before restarting.")
    elif data["status"] != "download-complete":
        stop("Offline transaction is incomplete, scheduled or stale.")
    if version == 1 and (not before or "rpmdb_cookie" in data):
        stop("Cannot verify continued validity of this older DNF5 transaction without a stored RPM cookie.")
    now = cookie()
    if (before and now != before) or (version == 2 and data.get("rpmdb_cookie") != now):
        stop("Offline transaction is stale or unverifiable. The installed RPM database may have changed.")
    digest = validate_payload(directory, folders, target, phase == "verify")
    # DNF changes status to ready when scheduling. Compare the remaining identity.
    data.pop("status")
    digest.update(json.dumps(data, sort_keys=True).encode())
    return f"{'scheduled' if scheduled else 'prepared'} {version} {digest.hexdigest()}"

def reboot(installed, target, before, prepared):
    # DNF5 does not expose a transaction-specific reboot lock/token. Keep its
    # native consent, but hold the actual terminal line until the last checks.
    import select
    import time
    if not os.isatty(3):
        stop("DNF confirmation requires a real terminal.")
    command = ["dnf", "--setopt=assumeyes=False", "--setopt=defaultyes=False", "offline", "reboot"]
    destination = f"The system will now reboot to upgrade to release version {target}.\n".encode()
    prompt = b"Is this ok [y/N]: "
    with subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.STDOUT) as request:
        transcript = b""
        deadline = time.monotonic() + 30
        while not transcript.endswith(prompt):
            if not select.select([request.stdout], [], [], max(0, deadline - time.monotonic()))[0]:
                request.terminate()
                stop("Timed out waiting for DNF reboot confirmation.")
            chunk = os.read(request.stdout.fileno(), 4096)
            if not chunk or len(transcript) > 65536:
                stop("Could not verify DNF reboot confirmation. Check DNF output and offline status.")
            sys.stderr.buffer.write(chunk)
            sys.stderr.flush()
            transcript += chunk
        if not transcript.endswith(destination + prompt):
            stop("DNF no longer reports the expected upgrade destination. Check offline status.")
        answer = os.read(3, 64)
        if answer.lower() not in (b"y\n", b"n\n", b"\n"):
            stop("Missing or invalid DNF answer. Enter y or n in the terminal.")
        if answer.lower() == b"y\n":
            # Never forward approval after a change while the prompt was open.
            if offline(installed, target, "confirm", before) != prepared:
                stop("Transaction changed during DNF confirmation. Inspect offline work.")
            power()
            check_conflicts()
        output, _ = request.communicate(answer)
        sys.stderr.buffer.write(output)
        if request.returncode:
            stop(f"DNF reboot request failed (exit {request.returncode}). Check offline status.")

def check_fedora_locations(row, release, arch):
    # A custom mirror may use an opaque path. Reject explicit contradictions
    # in Fedora-style paths or metalinks, and always check packages below.
    from urllib.parse import parse_qs, unquote, urlsplit
    for url in [*row["base_url"], row["metalink"], row["mirrorlist"]]:
        parsed = urlsplit(url)
        path = unquote(parsed.path)
        match = re.search(r"/(?:releases|updates)/([0-9]+)/(?:Everything/)?([^/]+)(?:/|$)", path)
        query = parse_qs(parsed.query)
        if ((match and match.groups() != (release, arch))
                or any(value != arch for value in query.get("arch", []))
                or any(value != f"fedora-{release}" and value != f"updates-released-f{release}"
                       for value in query.get("repo", [])
                       if re.fullmatch(r"(?:fedora-|updates-released-f)[0-9]+", value))):
            stop(f"Repository {row['id']} location contradicts Fedora {release} {arch}.")

def repositories(release):
    # A fresh system_cachedir also prevents reuse of the root cache. DNF
    # loads primary metadata for repo info. Compare against the pre-load list.
    with tempfile.TemporaryDirectory(prefix="fedora-upgrade-", dir="/var/tmp") as tmp:
        base = ["dnf", "--assumeno", "--setopt=assumeyes=False",
                "--setopt=*.skip_if_unavailable=False", "--releasever=" + release,
                "--setopt=system_cachedir=" + tmp, "--setopt=cachedir=" + tmp]
        def run(args, expected):
            proc = subprocess.run(["timeout", "-k", "2s", "90s", *base, *args],
                                  stdin=subprocess.DEVNULL, capture_output=True)
            errors = proc.stderr.decode(errors="replace")
            if proc.returncode:
                failed = [name for name in sorted(expected)
                          if re.search(r"(?<![\w.-])" + re.escape(name) + r"(?![\w.-])", errors)]
                label = ", ".join(failed or sorted(expected)) or "enabled repositories"
                reason = "metadata query failed (cause unknown)"
                if proc.returncode in (124, 137) or re.search("timed? out|timeout", errors, re.I):
                    reason = "metadata request timed out"
                elif re.search("404|unavailable|cannot download|failed to download|no mirrors", errors, re.I):
                    reason = "repository unavailable"
                stop(f"Fedora {release} ({label}): {reason}, DNF exit {proc.returncode}.")
            return proc.stdout

        def query(args, expected):
            try:
                rows = json.loads(run(args, expected))
            except ValueError:
                stop(f"Fedora {release}: invalid JSON from DNF repository query.")
            if not isinstance(rows, list):
                stop("Invalid repository list from DNF.")
            result = {}
            for row in rows:
                name = row["id"]
                if not re.fullmatch(r"[a-zA-Z0-9._:+-]+", name) or name in result or row["is_enabled"] is not True:
                    stop("Unexpected disabled, invalid or duplicate repository in DNF response.")
                result[name] = row
            return result
        # Match the effective DNF variables to the host without --forcearch
        # (which would relax architecture checks). Never display other vars.
        variables = {}
        for line in run(["--dump-variables"], ()).decode().splitlines():
            key, sep, value = line.partition(" = ")
            if sep and key in ("arch", "basearch", "releasever"):
                if key in variables:
                    stop("Ambiguous DNF variables. Check DNF configuration.")
                variables[key] = value
        native = os.uname().machine
        if variables != {"arch": native, "basearch": native, "releasever": release}:
            stop(f"DNF release or architecture differs from Fedora {release} {native}. Check DNF variables.")
        enabled = query(["repo", "list", "--enabled", "--json"], set())
        for name in ("fedora", "updates"):
            if name not in enabled:
                stop(f"Fedora {release} repository {name} is missing or disabled.")
        loaded = query(["--refresh", "repo", "info", "--enabled", "--json"], enabled)
        for name in enabled:
            row = loaded.get(name, {})
            paths = [p / "repodata/repomd.xml" for p in Path(tmp).iterdir()
                     if re.fullmatch(re.escape(name) + r"-[a-f0-9]{16}", p.name)]
            if (row.get("skip_if_unavailable") is not False
                    or type(row.get("pkgs")) is not int or row["pkgs"] <= 0
                    or type(row.get("available_pkgs")) is not int or not 0 < row["available_pkgs"] <= row["pkgs"]
                    or len(paths) != 1 or not paths[0].is_file() or not paths[0].stat().st_size):
                stop(f"Fedora {release} repository {name} was skipped or lacks usable fresh metadata.")
            if name in ("fedora", "updates"):
                check_fedora_locations(row, release, native)
        if loaded.keys() != enabled.keys():
            stop("Enabled repositories changed during the metadata check.")
        # Query only the just-loaded metadata. Package evidence works for
        # metalinks, mirrors and local repos without trusting URL spelling.
        fmt = "%{repoid} %{name} %{version} %{release} %{arch}\\n"
        rows = run(["--cacheonly", "repoquery", "--available", "--queryformat", fmt], enabled)
        usable = set()
        native_fedora = set()
        release_marker = False
        dist = re.compile(rf"(?:^|\.)fc{release}(?:\.|$)")
        for line in rows.decode().splitlines():
            name, package, version, build, arch = line.split()
            if name not in enabled:
                stop("Unexpected repository in cached package data.")
            if arch in (native, "noarch"):
                usable.add(name)
                if name == "fedora" and package == "fedora-release-common" and version == release:
                    release_marker = True
            if arch == native and dist.search(build):
                native_fedora.add(name)
        for name in enabled:
            if (name not in usable or name in ("fedora", "updates") and name not in native_fedora
                    or name == "fedora" and not release_marker):
                stop(f"Repository {name} lacks usable Fedora {release} {native} package evidence.")

try:
    operation, *args = sys.argv[1:]
    if operation == "power":
        power()
    elif operation == "cookie":
        print(cookie())
    elif operation == "download-cookie":
        print(download_cookie(*args))
    elif operation == "offline":
        print(offline(*args))
    elif operation == "reboot":
        reboot(*args)
    elif operation == "repositories":
        repositories(*args)
    else:
        stop("Unknown upgrade check.")
except Exception as error:
    stop(f"Cannot verify {operation} ({type(error).__name__}). Check data, permissions and Python dependencies.")
PY
}

upgrade_exit() {
  local rc="$1"
  trap - EXIT INT TERM
  if (( rc == 130 || rc == 143 )); then
    echo "[ERROR] Upgrade session interrupted. Review the last operation before continuing." >&2
  fi
  if (( rc != 0 )); then
    printf '[ERROR] Fedora system upgrade stopped (exit %s). %s\n' "$rc" "$UPGRADE_EFFECT" >&2
    printf 'Resolve the problem above before retrying --system-upgrade. Inspect staged work with sudo dnf offline status before restarting.\n' >&2
  fi
  exit "$rc"
}

upgrade_error() {
  printf '[ERROR] Fedora %s → %s: %s\n' "$FEDORA_VERSION" "$target" "$1" >&2
  case "${2:-1}" in
    130|143) exit "$2" ;;
    *) exit 1 ;;
  esac
}

upgrade_terminal() {
  [[ -t 0 && -t 1 && -t 2 ]]
}

upgrade_consent() {
  local reply
  while true; do
    if ! IFS= read -r -p "$1 [y/N]: " reply; then
      upgrade_error "No input received. Run interactively in a terminal."
    fi
    case "${reply,,}" in
      y|yes) return 0 ;;
      n|no|"") return 1 ;;
      *) echo "Enter yes or no." ;;
    esac
  done
}

upgrade_readiness() {
  upgrade_check power || upgrade_error "Cannot confirm external power. Connect AC and check power reporting." "$?"
  check_restart_requirements
  if [[ "$DNF_RESTART" != not-needed || "$FW_RESTART" != not-needed ]]; then
    upgrade_error "Restart checks (DNF: $DNF_RESTART, firmware: $FW_RESTART). $REBOOT_MESSAGE Check dnf needs-restarting and fwupdmgr get-devices --json before retrying."
  fi
}

inspect_offline() {
  local phase="${1:-inspect}" status
  offline_state="$(upgrade_check offline "$FEDORA_VERSION" "$target" "$phase" "$before")" ||
    upgrade_error "Cannot verify offline work. Inspect sudo dnf offline status and sudo dnf offline log --number=-1. Do not overwrite or reboot into unknown work." "$?"
  if [[ "$phase" != requested ]]; then
    status="$(LC_ALL=C dnf offline status </dev/null)" || upgrade_error "DNF offline status failed. Inspect DNF state and logs." "$?"
    case "$offline_state" in
      none) [[ "$status" == "No offline transaction is stored." ]] && return 0 ;;
      "prepared "*) [[ "$status" == "An offline transaction was initiated by the following command:"$'\n'* ]] && return 0 ;;
    esac
    upgrade_error "DNF status disagrees with the verified state. Inspect sudo dnf offline status."
  fi
}

require_empty_offline() {
  inspect_offline
  [[ "$offline_state" == none ]] || upgrade_error "Another transaction appeared. Inspect sudo dnf offline status."
}

upgrade_capabilities() {
  local version
  version="$(LC_ALL=C dnf --version)" || upgrade_error "Cannot query dnf. Check the DNF5 installation." "$?"
  [[ "$version" == "dnf5 version 5."* ]] || upgrade_error "The dnf command must provide DNF5. Check dnf --version."
  if ! dnf system-upgrade download --help >/dev/null ||
      ! dnf offline status --help >/dev/null || ! dnf offline reboot --help >/dev/null ||
      ! dnf check-upgrade --help >/dev/null; then
    upgrade_error "Missing DNF5 system-upgrade, offline or check-upgrade support. Check installed DNF5 commands."
  fi
}

probe_releases() {
  local release
  for release in "$FEDORA_VERSION" "$target"; do
    log "Checking all enabled Fedora $release repositories"
    upgrade_check repositories "$release" ||
      upgrade_error "Fedora $release metadata verification failed. Check connectivity, enabled repositories and mirror support for this release." "$?"
  done
}

# These command-local overrides keep native DNF review interactive even with
# assumeyes configured and prevent a mirror failure silently dropping a repo.
prepare_upgrade() {
  local rc=0
  local -a options=(--setopt=assumeyes=False '--setopt=*.skip_if_unavailable=False')
  upgrade_check cookie >/dev/null || upgrade_error "Verify python3-rpm and RPM database access." "$?"
  probe_releases
  if ! upgrade_consent "Prepare the upgrade from Fedora $FEDORA_VERSION to Fedora $target?"; then
    echo "Preparation cancelled."
    exit 0
  fi
  upgrade_readiness
  require_empty_offline
  UPGRADE_EFFECT="Current-release packages may have changed. No major upgrade was requested yet."
  dnf "${options[@]}" upgrade --refresh --releasever="$FEDORA_VERSION" || upgrade_error "Current package update failed or was cancelled. Review DNF output and complete regular updates." "$?"
  dnf "${options[@]}" check-upgrade --refresh --releasever="$FEDORA_VERSION" || rc=$?
  case "$rc" in
    0) ;;
    100) upgrade_error "Outstanding updates remain. Complete regular updates first." ;;
    *) upgrade_error "Cannot verify pending updates. Review dnf check-upgrade diagnostics." "$rc" ;;
  esac
  upgrade_readiness
  check_disk_space || upgrade_error "Check free space on / after the package update."
  upgrade_capabilities
  # The installed-release update can replace DNF and repository definitions.
  upgrade_check repositories "$target" ||
    upgrade_error "Recheck of Fedora $target metadata failed. Check connectivity and enabled repositories." "$?"
  require_empty_offline
  before="$(upgrade_check cookie)" || upgrade_error "Cannot record the current RPM state. Check python3-rpm." "$?"
  [[ -n "$before" ]] || upgrade_error "Empty RPM database cookie. Verify python3-rpm."
  UPGRADE_EFFECT="Current packages may have changed and an offline download may remain. No reboot was requested."
  dnf "${options[@]}" system-upgrade download --releasever="$target" ||
    upgrade_error "Download failed, was interrupted or was cancelled. Review DNF diagnostics and inspect offline work." "$?"
  # Pin the post-download cookie for all remaining checks, including DNF's prompt.
  before="$(upgrade_check download-cookie "$before" "$target")" ||
    upgrade_error "Cannot verify RPM database changes during download. Check fedora-gpg-keys, RPM keys and package history. Leave staged work untouched." "$?"
  [[ -n "$before" ]] || upgrade_error "Empty post-download RPM database cookie. Verify python3-rpm."
  inspect_offline
  [[ "$offline_state" == "prepared "* ]] || upgrade_error "DNF did not stage a verified upgrade. Inspect its output."
}

postpone_upgrade() {
  echo "Upgrade postponed. The download remains staged."
  if [[ "$offline_state" == "prepared 1 "* ]]; then
    warn "Inspect sudo dnf offline status and your package history before any manual recovery."
  else
    echo "Rerun --system-upgrade to verify the staged work again."
  fi
  echo "Only while this exact transaction remains verified and current, sudo dnf offline reboot installs the staged work."
}

offer_offline_reboot() {
  local prepared="$offline_state"
  log "Verifying staged RPM signatures, digests and package identities"
  inspect_offline verify
  [[ "$offline_state" == "$prepared" ]] || upgrade_error "Transaction changed. Inspect offline work before proceeding."
  upgrade_check power || upgrade_error "Connect external power before restarting." "$?"
  echo "Fedora $target is downloaded. Installation has not started."
  echo "Save your work. After boot, check cat /etc/fedora-release, test your desktop and applications, then run ordinary updates."
  if [[ "$prepared" == "prepared 1 "* ]]; then
    warn "This older DNF5 stores no RPM database cookie. A later run cannot safely resume it. If you postpone now, manual recovery may be necessary."
  fi
  if ! upgrade_consent "Restart now and install Fedora $target?"; then
    inspect_offline
    [[ "$offline_state" == "$prepared" ]] || upgrade_error "Transaction changed. Inspect offline work before proceeding."
    postpone_upgrade
    return
  fi
  upgrade_readiness
  inspect_offline
  [[ "$offline_state" == "$prepared" ]] || upgrade_error "Transaction changed after confirmation. Inspect offline work before proceeding."
  upgrade_check power || upgrade_error "Power was lost. Reconnect AC before restarting." "$?"
  if [[ -n "$before" ]]; then
    UPGRADE_EFFECT="Current packages may have changed and an offline download exists."
  fi
  UPGRADE_EFFECT+=" A restart may now be scheduled. Check offline status and system update links."
  upgrade_check reboot "$FEDORA_VERSION" "$target" "$before" "$prepared" ||
    upgrade_error "DNF reboot request failed. Check the scheduled state before rebooting." "$?"
  inspect_offline requested
  if [[ "$offline_state" == "$prepared" ]]; then
    echo "DNF did not schedule the restart."
    postpone_upgrade
  elif [[ "$offline_state" == "scheduled ${prepared#prepared }" ]]; then
    echo "DNF scheduled the verified upgrade. Keep external power connected and installation uninterrupted."
  else
    upgrade_error "Cannot confirm the reboot request. Check DNF status and system update links immediately."
  fi
}

system_upgrade() {
  local result state latest current following released due remaining target before="" offline_state
  [[ "$FEDORA_VERSION" =~ ^[1-9][0-9]{0,3}$ ]] || die "Cannot compute a safe candidate. Check rpm -E %fedora."
  target=$((FEDORA_VERSION + 1))
  if (( DRY_RUN )); then
    cat <<PLAN
Fedora $FEDORA_VERSION → $target is the local candidate only. Availability has not been checked.
Would require root, a terminal, DNF5, verified offline state, external laptop power,
clear restart and shutdown checks and verified stable release information.
Before a new download: check $MIN_FREE_PERCENT% and $MIN_FREE_GB GB on / and fresh metadata for both releases.
Ask separately about early (under $SYSTEM_UPGRADE_WAIT_DAYS days), unknown-age or expired targets.
Confirm preparation, update current packages, recheck readiness and download one release.
Only a verified transaction and fresh consent can request an offline reboot.
PLAN
    return
  fi
  upgrade_terminal || upgrade_error "Run in an interactive terminal without pipes or redirection."
  [[ ! -v DNF_SYSTEM_UPGRADE_NO_REBOOT ]] || upgrade_error "Unset DNF_SYSTEM_UPGRADE_NO_REBOOT before trying to schedule a restart."
  acquire_lock
  python3 -I -B -c 'import tomllib' 2>/dev/null || upgrade_error "Install Python 3.11 or later with tomllib."
  command -v timeout >/dev/null || upgrade_error "Install GNU timeout from coreutils."
  upgrade_capabilities
  inspect_offline
  if [[ "$offline_state" == none ]]; then
    check_disk_space || upgrade_error "Check available space on /."
  fi
  result="$(run_release_check)" || upgrade_error "Cannot verify stable releases. Check network, TLS, Python 3 and timeout." "$?"
  read -r state latest current following released due remaining <<< "$result"
  if [[ "$current" == expired ]]; then
    warn "Installed Fedora $FEDORA_VERSION is unsupported and receives no security fixes."
  elif [[ "$current" == unknown ]]; then
    warn "Support status for Fedora $FEDORA_VERSION is unknown."
  fi
  case "$state" in
    current)
      [[ "$offline_state" == none ]] || upgrade_error "Staged work conflicts with release data. Verify the release list."
      echo "Fedora $FEDORA_VERSION is the latest verified stable release."
      return ;;
    early|eligible|unknown) ;;
    *) upgrade_error "Cannot verify stable Fedora $target. Check Fedora's release list for missing or stale data." ;;
  esac
  log "Installed Fedora $FEDORA_VERSION, target Fedora $target, latest stable Fedora $latest"
  if (( latest > target )); then
    echo "Further releases need separate manual upgrades."
  fi
  command -v rpmkeys >/dev/null || upgrade_error "Install rpmkeys to verify staged package signatures."
  echo "Back up important files. Keep external power connected and do not interrupt installation."
  upgrade_readiness
  if [[ "$state" == early ]]; then
    echo "Released $released. Recommended on $due ($remaining days remaining)."
    upgrade_consent "Proceed early?" || { echo "Upgrade cancelled."; return; }
  elif [[ "$state" == unknown ]]; then
    upgrade_consent "Release age is unknown. Proceed anyway?" || { echo "Upgrade cancelled."; return; }
  fi
  if [[ "$following" == expired ]]; then
    warn "Fedora $target is expired. No security fixes, mirrors may be unavailable and a further manual upgrade is required."
    upgrade_consent "Proceed through this expired release?" || { echo "Upgrade cancelled."; return; }
  elif [[ "$following" == unknown ]]; then
    warn "Support status for Fedora $target is unknown."
  fi
  if [[ "$offline_state" == none ]]; then
    prepare_upgrade
  fi
  offer_offline_reboot
}

run_release_check() (
  unset BASH_ENV ENV
  export -f release_info
  export SYSTEM_UPGRADE_WAIT_DAYS
  # shellcheck disable=SC2016 # positional parameter belongs to the child
  timeout -k 1s 10s bash --noprofile --norc -c 'release_info "$1"' check "$FEDORA_VERSION"
)

main() {
  parse_args "$@"
  if (( SYSTEM_UPGRADE && ! DRY_RUN )); then
    UPGRADE_EFFECT="No packages were changed by this invocation."
    trap 'upgrade_exit "$?"' EXIT
    trap 'exit 130' INT
    trap 'exit 143' TERM
  fi
  if [[ -n "$USER_FLATPAK_DIR" ]]; then
    if [[ -z "${SUDO_USER:-}" || "$SUDO_USER" == root ]] || ! id "$SUDO_USER" >/dev/null 2>&1; then
      die "--user-flatpak-dir requires a valid non-root SUDO_USER; run through sudo from that account."
    fi
  fi
  require_fedora
  require_root_unless_dry_run
  if (( SYSTEM_UPGRADE )); then
    system_upgrade
    return
  fi

  if [[ "$DRY_RUN" -eq 1 ]]; then
    local restart_plan="check package and firmware restart requirements without restarting"
    if [[ "$SKIP_REBOOT_CHECK" -eq 1 ]]; then
      restart_plan="skip package and firmware restart checks (--skip-reboot-check)"
    fi
    cat <<PLAN
Fedora update dry-run; no update commands will be executed.

Would perform:
  - require at least ${MIN_FREE_PERCENT}% and ${MIN_FREE_GB} GB available on / before starting updates
  - dnf upgrade --refresh (interactive unless --yes is supplied)
  - query system Flatpak updates and ask before applying them
  - when run through sudo, query that user's Flatpak updates separately
  - query Snap updates and ask before applying them
  - query firmware updates last and ask before applying them, without a reboot prompt
  - $restart_plan
  - summarize failures and declined updates; return nonzero if any operation failed
The script's installation prompts are accepted when --yes is supplied.
PLAN
    if [[ -n "$USER_FLATPAK_DIR" ]]; then
      printf 'Personal Flatpak installation for %s: %s\n' "$SUDO_USER" "$USER_FLATPAK_DIR"
    fi
    return
  fi

  acquire_lock
  check_disk_space || return 1
  trap 'finalize_run "$?"' EXIT
  trap 'abort_run INT 130' INT
  trap 'abort_run TERM 143' TERM

  local dnf_rc=0
  update_dnf || dnf_rc=$?
  if [[ "$dnf_rc" -ne 0 ]]; then
    record_failure "DNF package update (exit $dnf_rc)" "$dnf_rc"
    STOPPED_AFTER_DNF=1
    check_restart_requirements
    RESTART_CHECKS_COMPLETE=1
    RUN_COMPLETE=1
    return 1
  fi
  update_flatpak_if_installed
  update_snap_if_installed
  update_fwupd_if_installed
  check_restart_requirements
  RESTART_CHECKS_COMPLETE=1
  RUN_COMPLETE=1
  [[ "${#FAILED_OPERATIONS[@]}" -eq 0 ]]
}

if [[ "${BASH_SOURCE[0]:-$0}" == "$0" ]]; then
  main "$@"
fi
