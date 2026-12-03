#!/usr/bin/env bash
# Report Linux system health and reclaim space from known maintenance targets.

print_help() {
    cat <<HELP
Usage: $0 [--apply | --apply-all] [--dry-run] [--yes]
       [--t3-releases] [--docker-build-cache] [--firewall-details]

Report on local disk space, update age, system health and cleanup candidates.
Run as your normal user. Fedora and Omarchy have distro-specific reporting.

  --apply               Clean npm, Go and Fedora downloaded-package caches on /.
  --t3-releases         Include inactive T3 Code releases; keep a rollback copy.
  --docker-build-cache  Include unused build cache older than 7 days on local Docker.
  --apply-all           Apply standard cleanup and both optional actions.
  --firewall-details    Show detailed firewalld or UFW status via terminal sudo.
  --dry-run             Preview selected actions without cleaning or invoking sudo.
  --yes                 Skip the apply prompt and use noninteractive sudo.
  --help, -h            Show this help and exit.
HELP
}

warn() { printf 'Warning: %s\n' "$*" >&2; }
have() { command -v "$1" >/dev/null 2>&1; }

parse_args() {
    local arg
    apply=0 dry_run=0 yes=0 include_t3=0 include_docker=0 include_firewall_details=0
    for arg in "$@"; do
        case "$arg" in
            -h|--help) print_help; exit 0 ;;
            --apply) apply=1 ;;
            --apply-all) apply=1 include_t3=1 include_docker=1 ;;
            --dry-run) dry_run=1 ;;
            --yes) yes=1 ;;
            --t3-releases) include_t3=1 ;;
            --docker-build-cache) include_docker=1 ;;
            --firewall-details) include_firewall_details=1 ;;
            *) warn "Unknown argument: $arg"; return 2 ;;
        esac
    done
    if (( yes && ! apply )); then
        warn '--yes requires --apply or --apply-all.'
        return 2
    fi
}

# Btrfs subvolumes can have distinct device numbers while sharing one pool.
filesystem_key() {
    local fields type uuid device
    [[ -e "$1" ]] || return 1
    fields=$(findmnt -rn -T "$1" -o FSTYPE,UUID) || return 1
    read -r type uuid <<< "$fields"
    if [[ "$type" == btrfs ]]; then
        [[ -n "$uuid" ]] || return 1
        printf 'btrfs:%s\n' "$uuid"
    elif [[ -n "$type" ]]; then
        device=$(findmnt -rn -T "$1" -o MAJ:MIN) || return 1
        [[ "$device" =~ ^[0-9]+:[0-9]+$ ]] || return 1
        printf 'device:%s\n' "$device"
    else
        return 1
    fi
}

on_system_drive() {
    local key
    key=$(filesystem_key "$1") && [[ -n "$root_key" && "$key" == "$root_key" ]]
}

disk_report() {
    python3 - <<'PY'
import json
import os
import subprocess
import sys

mounts = json.loads(subprocess.check_output([
    "findmnt", "--json", "--list", "--output", "TARGET,SOURCE,FSTYPE,MAJ:MIN,UUID"
]))["filesystems"]
pools = {}
for mount in mounts:
    path, source, kind = (mount[k] for k in ("target", "source", "fstype"))
    # Include block-backed local mounts and common local pools with virtual sources.
    if path != "/" and not (
        source.startswith("/dev/") or kind in {"zfs", "bcachefs", "btrfs"}
    ):
        continue
    try:
        usage = os.statvfs(path)
    except OSError as error:
        print(f"Warning: cannot measure {path!r}: {error.strerror}", file=sys.stderr)
        continue
    if usage.f_blocks <= 0:
        continue
    uuid = mount["uuid"]
    key = ("btrfs", uuid) if kind == "btrfs" and uuid else mount["maj:min"]
    fraction = max(0, usage.f_bavail) / usage.f_blocks
    available = max(0, usage.f_bavail) * usage.f_frsize
    pools.setdefault(key, []).append((path, fraction, available))

for readings in pools.values():
    path, fraction, available = min(readings, key=lambda reading: reading[1])
    paths = ", ".join(ascii(reading[0]) for reading in readings)
    status = "WARNING" if fraction < 0.10 else "OK"
    limited = f" at {path!r}" if len(readings) > 1 else ""
    print(f"  {status} {paths}: {available / 2**30:.1f} GiB available "
          f"({fraction:.1%}){limited}")
PY
}

free_bytes() {
    local result
    result=$(df -B1 --output=avail -- /) || return 1
    [[ "$result" =~ ([0-9]+)[[:space:]]*$ ]] || return 1
    printf '%s\n' "${BASH_REMATCH[1]}"
}

show_size() {
    local size
    size=$(du -shx -- "$2" 2>/dev/null) || {
        printf '  %s: size unavailable or partial\n' "$1"
        return
    }
    printf '  %s: %s\n' "$1" "${size%%$'\t'*}"
}

show_large_directories() {
    local path size partial
    local -a sizes=()
    for path in /usr /var/lib /var/cache /var/log /opt; do
        on_system_drive "$path" || continue
        partial=
        size=$(timeout 8s du -sx -B1 -- "$path" 2>/dev/null) || partial=' (partial)'
        if [[ -n "$size" ]]; then
            sizes+=("$size$partial")
        else
            printf '  %q: size unavailable\n' "$path"
        fi
    done
    if (( ${#sizes[@]} )); then
        printf '%s\n' "${sizes[@]}" | LC_ALL=C sort -nr | numfmt --field=1 --to=iec-i
    fi
    if on_system_drive "$HOME"; then
        printf '  Largest home entries on that filesystem:\n'
        timeout 8s du -0 -x -B1 --max-depth=1 -- "$HOME" 2>/dev/null |
            python3 -c '
import os
import sys
entries = [line.split(b"\t", 1) for line in sys.stdin.buffer.read().split(b"\0") if line]
sizes = sorted(((int(size), path) for size, path in entries if path != os.fsencode(sys.argv[1])),
               reverse=True)
for size, path in sizes[:8]:
    print(f"    {size / 2**30:.2f} GiB  {os.fsdecode(path)!r}")' "$HOME"
        if (( PIPESTATUS[0] != 0 )); then
            printf '    Home size measurements are partial or unavailable.\n'
        fi
    fi
}

fedora_update_age() {
    python3 - "$dnf" "$dnf_state" <<'PY'
import datetime
import json
import os
import re
import shlex
import subprocess
import sys
import time

env = dict(os.environ, LC_ALL="C")

def history(*arguments):
    return subprocess.check_output(
        [sys.argv[1], f"--setopt=logdir={sys.argv[2]}", f"--setopt=cachedir={sys.argv[2]}/cache",
         "--no-plugins", "history", *arguments],
        env=env, text=True, stderr=subprocess.DEVNULL, timeout=10,
    )

def is_upgrade(description, actions):
    upgrade = {"upgrade", "up", "update", "upgrade-minimal", "distro-sync"}
    other = {"install", "remove", "erase", "autoremove", "reinstall", "downgrade"}
    try:
        words = shlex.split(description or "")
    except ValueError:
        words = []
    command = next((word for word in words if word in upgrade or word in other), None)
    if command in other:
        return False
    return bool(actions) and (command in upgrade or any(a in {"Upgrade", "U"} for a in actions))

try:
    records = json.loads(history("list", "--json"))
    stamps = [r["end_time"] for r in records
              if r["status"] == "Ok" and is_upgrade(r.get("command_line"), r["actions"])]
except (subprocess.SubprocessError, ValueError, TypeError, KeyError):
    # Older DNF5 builds expose history only as text. Use each transaction's
    # status and package actions rather than treating an invocation as success.
    try:
        stamps = []
        ids = re.findall(r"^\s*(\d+)\s", history("list"), re.MULTILINE)
        for offset in range(0, len(ids), 20):
            details = history("info", *ids[offset:offset + 20])
            for transaction in re.split(r"^Transaction ID\s*:", details, flags=re.MULTILINE):
                if not re.search(r"^Status[ \t]*:[ \t]*Ok[ \t]*$", transaction, re.MULTILINE):
                    continue
                description = re.search(r"^Description[ \t]*:[ \t]*(.*)$", transaction, re.MULTILINE)
                actions = re.findall(r"^[ \t]+(Upgrade|Install)[ \t]+\S", transaction, re.MULTILINE)
                if not is_upgrade(description[1] if description else "", actions):
                    continue
                date = re.search(r"^End time[ \t]*:[ \t]*(.+)$", transaction, re.MULTILINE)
                if date:
                    stamps.append(datetime.datetime.fromisoformat(date[1].strip()).timestamp())
            if stamps:
                break
    except (subprocess.SubprocessError, ValueError):
        stamps = []

now = time.time()
stamps = [stamp for stamp in stamps if isinstance(stamp, (int, float)) and 0 < stamp <= now]
if not stamps:
    print("  Update age: unknown (no usable successful upgrade in DNF history).")
else:
    last = max(stamps)
    age = (now - last) / 3600
    date = datetime.datetime.fromtimestamp(last).astimezone().isoformat(timespec="seconds")
    status = "WARNING" if age > 72 else "OK"
    print(f"  {status} last Fedora package upgrade: {date} ({age:.1f} hours ago)")
    if age > 72:
        print("  Run the Fedora updater (os/fedora/fedora-update-all.sh) when ready.")
PY
}

omarchy_update_age() {
    local logfile
    logfile=$(timeout 5s pacman-conf LogFile 2>/dev/null) || return 1
    [[ "$logfile" == /* && -f "$logfile" ]] || return 1
    python3 - "$logfile" <<'PYTHON'
from datetime import datetime
import re
import sys

full = transaction = False
last = None
with open(sys.argv[1], encoding="utf-8", errors="replace") as log:
    for line in log:
        entry = re.fullmatch(r"\[([^]]+)\] \[(PACMAN|ALPM)\] (.*)\n?", line)
        if not entry:
            continue
        stamp, source, message = entry.groups()
        if source == "PACMAN" and message.startswith("Running "):
            full = transaction = False
        elif source == "PACMAN" and message == "starting full system upgrade":
            full, transaction = True, False
        elif source == "ALPM" and message == "transaction started":
            transaction = full
        elif source == "ALPM" and message.startswith("transaction "):
            if transaction and message == "transaction completed":
                try:
                    last = datetime.fromisoformat(stamp).astimezone()
                except ValueError:
                    pass
            full = transaction = False

if last is None:
    sys.exit(1)
age = (datetime.now().astimezone() - last).total_seconds() / 3600
status = "WARNING" if age > 72 else "OK"
print(f"  {status} last completed Omarchy package upgrade: {last.isoformat()} ({age:.1f} hours ago)")
if age > 72:
    print("  Run the Omarchy updater (os/omarchy/omarchy-update-all.sh) when ready.")
PYTHON
}

health_report() {
    local status output result
    printf '\nSystem health\n'
    if [[ -n "$dnf" ]]; then
        fedora_update_age || printf '  Update age: unavailable\n'
        result=0
        output=$(LC_ALL=C timeout 12s "$dnf" "--setopt=logdir=$dnf_state" \
            "--setopt=cachedir=$dnf_state/cache" -C '--disable-repo=*' needs-restarting --reboothint 2>/dev/null) || result=$?
        if (( result == 0 )); then
            printf '  Reboot: none indicated by DNF\n'
        elif (( result == 1 )) && [[ "${output,,}" == *reboot* ]] &&
            [[ "${output,,}" == *required* || "${output,,}" == *recommended* ]]; then
            printf '  WARNING reboot indicated by DNF\n'
        else
            printf '  Reboot: DNF check unavailable\n'
        fi
    elif [[ ${distro:-} == omarchy ]]; then
        omarchy_update_age 2>/dev/null || printf '  Omarchy package upgrade age: unavailable\n'
        if [[ -e "$HOME/.local/state/omarchy/reboot-required" || -e /run/reboot-required ]]; then
            printf '  WARNING reboot requested by the system\n'
        else
            printf '  Reboot: no Omarchy reboot marker found\n'
        fi
    else
        printf '  Update age: unavailable (Fedora with DNF5 required)\n'
        if [[ -e /run/reboot-required ]]; then
            printf '  WARNING reboot requested by the system\n'
        fi
    fi

    if have systemctl; then
        if status=$(timeout 5s systemctl --no-pager --no-legend --plain --failed 2>/dev/null); then
            if [[ -n "$status" ]]; then
                printf '  WARNING failed systemd units:\n%s\n' "$status"
            else
                printf '  Failed systemd units: none\n'
            fi
        else
            printf '  Failed systemd units: unavailable\n'
        fi
    fi
    if [[ "$root_key" == btrfs:* ]] && have btrfs; then
        if output=$(timeout 8s btrfs device stats / 2>/dev/null); then
            printf '  Btrfs device counters:\n%s\n' "$output"
            if awk 'NF >= 2 && $NF ~ /^[0-9]+$/ && $NF > 0 {found=1} END {exit !found}' <<< "$output"; then
                printf '  WARNING nonzero Btrfs device error counters\n'
            fi
        else
            printf '  Btrfs device counters: unavailable\n'
        fi
        if output=$(LC_ALL=C timeout 8s btrfs scrub status / 2>&1) &&
            [[ "${output,,}" != *'permission denied'* ]]; then
            printf '  Btrfs scrub status:\n%s\n' "$output"
            if grep -Eq '^[[:space:]]*Uncorrectable:[[:space:]]*[1-9][0-9]*' <<< "$output"; then
                printf '  WARNING last scrub recorded uncorrectable errors\n'
            fi
            status=$(sed -nE 's/^[[:space:]]*(Scrub started|Last scrub):[[:space:]]*(.*)$/\2/p' <<< "$output" | head -n 1)
            if [[ -n "$status" ]] && result=$(LC_ALL=C date -d "$status" +%s 2>/dev/null) &&
                (( $(date +%s) - result > 30 * 86400 )); then
                printf '  WARNING last recorded Btrfs scrub started over 30 days ago\n'
            fi
        else
            printf '  Btrfs scrub status: unavailable\n'
        fi
    fi
    if have journalctl; then
        timeout 5s journalctl --disk-usage --no-pager || printf '  Journal usage: unavailable\n'
    fi
    if have flatpak; then
        printf '  Flatpak runtimes (reported install sizes can share objects):\n'
        timeout 8s flatpak list --runtime --columns=application,branch,installation,size ||
            printf '  Flatpak inventory: unavailable\n'
    fi
}

firewall_report() {
    local output zones
    printf '\nFirewall and listening ports\n'
    if [[ ${distro:-} == omarchy ]]; then
        output=$(timeout 5s systemctl is-active ufw.service 2>/dev/null)
        case "$output" in
            active)
                printf '  UFW service: active (rules are available with --firewall-details)\n' ;;
            inactive|failed)
                printf '  WARNING UFW service: %s\n' "$output" ;;
            *) printf '  UFW service status: unavailable\n' ;;
        esac
    elif have firewall-cmd; then
        output=$(LC_ALL=C timeout 10s firewall-cmd --state 2>&1)
        case "$output" in
            running)
                printf '  firewalld: running\n'
                if zones=$(timeout 10s firewall-cmd --get-active-zones 2>/dev/null); then
                    printf '%s\n' "${zones:-  No active zones}"
                else
                    printf '  Active firewalld zones: unavailable\n'
                fi
                # Detailed zone reads ask polkit for configuration privileges.
                printf '  Detailed firewall rules are available with --firewall-details.\n'
                ;;
            'not running') printf '  WARNING firewalld is not running\n' ;;
            *)
                if have systemctl && timeout 5s systemctl is-active --quiet firewalld.service; then
                    printf '  firewalld service: active (firewall query unavailable)\n'
                else
                    printf '  firewalld status: unavailable\n'
                fi
                ;;
        esac
    else
        printf '  firewalld status: unavailable (firewall-cmd missing)\n'
    fi
    if have ss; then
        printf '  Non-loopback TCP/UDP listeners:\n'
        if output=$(timeout 5s ss -H -lntu 2>/dev/null); then
            output=$(awk '$5 !~ /^(127[.]|\[::1\][:%]|\[::1%|::1:|\[::ffff:127[.])/ && NF' <<< "$output")
            printf '%s\n' "${output:-  none}"
        else
            printf '  Listener inventory: unavailable\n'
        fi
    fi
    if local_docker; then
        printf '  Published ports on local Docker:\n'
        if output=$(docker_local ps --format '{{.Names}}\t{{.Ports}}' 2>/dev/null); then
            output=$(awk '/->/ {print}' <<< "$output")
            printf '%s\n' "${output:-  none}"
        else
            printf '  Docker port inventory: unavailable\n'
        fi
    elif have docker; then
        printf '  Docker port inventory: no verified running local daemon\n'
    fi
}

local_docker() {
    local endpoint
    have "${docker_bin:-docker}" && have systemctl || return 1
    [[ -z "${DOCKER_HOST:-}" && "${DOCKER_CONTEXT:-default}" == default ]] || return 1
    [[ -S /var/run/docker.sock ]] &&
        [[ "$(stat -Lc %u -- /var/run/docker.sock)" == 0 ]] &&
        timeout 5s systemctl is-active --quiet docker.service || return 1
    endpoint=$(docker_local context inspect default --format '{{.Endpoints.docker.Host}}' 2>/dev/null) || return 1
    [[ "$endpoint" == unix:///var/run/docker.sock ]]
}

docker_local() {
    timeout 8s "${docker_bin:-docker}" --context default "$@"
}

docker_cache_eligible() {
    local builder driver root details args config containerd_root
    local_docker || return 1
    builder=$(LC_ALL=C docker_local buildx inspect default 2>/dev/null) || return 1
    [[ $(awk '$1=="Driver:" {print $2}' <<< "$builder") == docker &&
        $(awk '$1=="Endpoint:" {print $2}' <<< "$builder") == default ]] || return 1
    details=$(docker_local info --format '{{.DockerRootDir}}|{{.Driver}}' 2>/dev/null) || return 1
    IFS='|' read -r root driver <<< "$details"
    [[ "$root" == /* ]] && on_system_drive "$root" || return 1
    case "$driver" in
        overlay2) return 0 ;;
        overlayfs)
            # Verify the packaged external containerd's root as well as DockerRootDir.
            have containerd && have ps || return 1
            args=$(ps -C containerd -o args= 2>/dev/null) || return 1
            [[ "$args" == /usr/bin/containerd || "$args" == /usr/sbin/containerd ]] || return 1
            args=$(ps -C dockerd -o args= 2>/dev/null) || return 1
            [[ "$args" == *' --containerd=/run/containerd/containerd.sock'* && -S /run/containerd/containerd.sock ]] || return 1
            config=$(timeout 5s containerd config dump 2>/dev/null) || return 1
            containerd_root=$(sed -nE "s/^root[[:space:]]*=[[:space:]]*['\"]([^'\"]+)['\"]$/\1/p" <<< "$config")
            [[ "$containerd_root" == /* ]] && on_system_drive "$containerd_root"
            ;;
        *) return 1 ;;
    esac
}

# A cleanup target must be an ordinary cache directory with no mounted subtree.
cache_on_system_drive() {
    local resolved mount mounts
    [[ -d "$1" && ! -L "$1" ]] || return 1
    resolved=$(realpath -e -- "$1") && on_system_drive "$resolved" || return 1
    mounts=$(findmnt -rn -o TARGET) || return 1
    [[ -n "$mounts" ]] || return 1
    while IFS= read -r mount; do
        # Raw findmnt output escapes whitespace and other special characters.
        printf -v mount '%b' "$mount"
        [[ "$mount" != "$resolved" && "$mount" != "$resolved/"* ]] || return 1
    done <<< "$mounts"
}

system_package_target() {
    [[ "$1" == /var/cache/libdnf5 && "$(realpath -e -- "$1")" == "$1" &&
        "$(stat -c %u -- "$1")" == 0 && ! -w "$1" &&
        ! -e /system-update && ! -L /system-update &&
        ! -e /etc/system-update && ! -L /etc/system-update ]] && cache_on_system_drive "$1"
}

npm_command() {
    local runner=npm
    if [[ ${distro:-} == omarchy ]]; then
        local PATH=/usr/bin:/bin
        runner=/usr/bin/npm
        [[ -x "$runner" && -x /usr/bin/node ]] || return 1
    fi
    (cd / && npm_config_logs_max=0 npm_config_update_notifier=false "$runner" "$@")
}

go_command() {
    if [[ ${distro:-} == omarchy ]]; then
        [[ -x /usr/bin/go ]] || return 1
        (cd / && PATH=/usr/bin:/bin GOTOOLCHAIN=local GOTELEMETRY=off /usr/bin/go "$@")
    else
        (cd / && GOTOOLCHAIN=local GOTELEMETRY=off go "$@")
    fi
}

user_cache_target() {
    local path real_home
    [[ "$1" == /* && -d "$1" && ! -L "$1" ]] || return 1
    path=$(realpath -e -- "$1") && real_home=$(realpath -e -- "$HOME") || return 1
    [[ "$path" == "$real_home/"* && "$path" == "$1" ]] &&
        cache_on_system_drive "$path"
}

npm_cache_target() {
    local path="$1/_cacache" unexpected
    user_cache_target "$path" || return 1
    unexpected=$(find "$path" -mindepth 1 -maxdepth 1 \
        ! \( -type d \( -name content-v2 -o -name index-v5 -o -name tmp \) \) -print -quit) || return 1
    [[ -z "$unexpected" ]]
}

go_cache_target() {
    user_cache_target "$1" && [[ -f "$1/README" && ! -L "$1/README" ]] &&
        grep -qx 'This directory holds cached build artifacts from the Go build system.' "$1/README" ||
        return 1
    # Go recursively removes every hex shard and log.txt, even if they contain
    # unrelated files. Accept only the layout of build and executable entries.
    python3 - "$1" <<'PY'
import os
import re
import sys

try:
    with os.scandir(sys.argv[1]) as root:
        for shard in root:
            if shard.name == "log.txt" and not shard.is_file(follow_symlinks=False):
                sys.exit(1)
            if not re.fullmatch(r"[0-9a-f]{2}", shard.name):
                continue
            if not shard.is_dir(follow_symlinks=False):
                sys.exit(1)
            with os.scandir(shard.path) as entries:
                for entry in entries:
                    if not re.fullmatch(shard.name + r"[0-9a-f]{62}-[ad]", entry.name):
                        sys.exit(1)
                    if entry.is_file(follow_symlinks=False):
                        continue
                    if not entry.name.endswith("-d") or not entry.is_dir(follow_symlinks=False):
                        sys.exit(1)
                    with os.scandir(entry.path) as executables:
                        if any(not exe.is_file(follow_symlinks=False) or not os.access(exe.path, os.X_OK)
                               for exe in executables):
                            sys.exit(1)
except OSError:
    sys.exit(1)
PY
}

t3_releases() {
    python3 - "$@" <<'PY'
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys

home = Path.home()
install = home / ".local/opt/t3code"
releases = install / "releases"
mode = sys.argv[1]
uid = os.getuid()
if sys.version_info < (3, 11):
    sys.exit("T3 Code cleanup requires Python 3.11 or newer.")
digest = re.compile(r"[a-f0-9]{64}")

def eligible_releases():
    if releases.resolve(strict=True) != releases or not releases.is_dir():
        raise ValueError("the releases directory is redirected")
    current = (install / "current").resolve(strict=True)
    entries = [path for path in releases.iterdir()
               if digest.fullmatch(path.name) and not path.is_symlink()
               and path.is_dir() and path.stat().st_uid == uid
               and (path / "AppRun").is_file() and os.access(path / "AppRun", os.X_OK)]
    if not (install / "current").is_symlink() or current not in entries:
        raise ValueError("current does not identify a valid extracted release")
    image = install / "T3-Code.AppImage"
    if image.is_symlink() or not image.is_file():
        raise ValueError("the installed AppImage is missing or redirected")
    with image.open("rb") as stream:
        image_digest = hashlib.file_digest(stream, "sha256").hexdigest()
    protected = {current, releases / image_digest}
    older = [path for path in entries if path not in protected]
    if older:
        protected.add(max(older, key=lambda path: (path.stat().st_mtime_ns, path.name)))

    shortcut = home / ".local/bin/t3code"
    if shortcut.is_symlink():
        target = shortcut.resolve()
        protected.update(path for path in older if path == target or path in target.parents)
    open_files = subprocess.check_output(
        ["lsof", "-nP", "-u", str(uid)], text=True, errors="replace",
        stderr=subprocess.DEVNULL, timeout=10,
    )
    launcher = install / "launcher.sh"
    if str(launcher) in open_files:
        raise ValueError("the installed T3 Code launcher is still open")
    process_args = []
    for proc in Path("/proc").iterdir():
        try:
            if not proc.name.isdecimal() or proc.stat().st_uid != uid:
                continue
            args = os.fsdecode((proc / "cmdline").read_bytes()).split("\0")
        except (FileNotFoundError, ProcessLookupError, PermissionError):
            continue
        process_args.extend(args)
        if not args or Path(args[0]).name not in {"bash", "sh", "dash"}:
            continue
        # A foreground launcher can still roll back after dropping its lock.
        if any(Path(arg).name == "t3code.sh" or arg in {str(launcher), str(shortcut)}
               for arg in args[1:]):
            raise ValueError("a T3 Code launcher is still running")

    data_dirs = {home / ".local/share", Path(os.environ.get("XDG_DATA_HOME") or home / ".local/share")}
    data_dirs.update(Path(path) for path in
                     (os.environ.get("XDG_DATA_DIRS") or "/usr/local/share:/usr/share").split(":")
                     if path.startswith("/"))
    desktop_texts = [entry.read_text(errors="replace").replace("\\\\", "\\")
                     for data in data_dirs if data.is_absolute()
                     for entry in (data / "applications").rglob("*.desktop") if entry.is_file()]
    mounts = json.loads(subprocess.check_output(
        ["findmnt", "--json", "--list", "--output", "TARGET"], timeout=8,
    ))["filesystems"]
    mounted_paths = [Path(mount["target"]) for mount in mounts]
    return sorted(path.name for path in older if path not in protected
                  and str(path) not in open_files
                  and not any(str(path) in arg for arg in process_args)
                  and not any(str(path) in entry or path.as_uri() in entry for entry in desktop_texts)
                  and not any(path == mount or path in mount.parents for mount in mounted_paths))

try:
    if mode == "plan":
        print("\n".join(eligible_releases()))
    else:
        lock_path = install / "launcher.lock"
        fd = os.open(lock_path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as lock:
            info = os.fstat(lock.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_uid != uid or info.st_nlink != 1:
                raise ValueError("invalid launcher lock")
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            if eligible_releases() != sys.argv[2].splitlines():
                raise ValueError("release inventory or usage changed; rerun the preview")
            if not shutil.rmtree.avoids_symlink_attacks:
                raise ValueError("safe recursive removal is unavailable")
            release_fd = os.open(releases, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
            try:
                for name in sys.argv[2].splitlines():
                    shutil.rmtree(name, dir_fd=release_fd)
                    print(f"  Removed T3 Code release {name}")
            finally:
                os.close(release_fd)
except (OSError, ValueError, subprocess.SubprocessError) as error:
    print(f"T3 Code cleanup unavailable: {error}", file=sys.stderr)
    sys.exit(1)
PY
}

collect_cleanup() {
    local config target name usage
    printf '\nSystem-drive cleanup plan\n'
    npm_cache='' go_cache='' package_cache='' t3_targets='' docker_ready=0
    if (( EUID != 0 )) && have npm &&
        config=$(npm_command config get cache 2>/dev/null) &&
        npm_cache_target "${config%/}"; then
        npm_cache=${config%/}
        show_size 'npm package cache' "$npm_cache/_cacache"
    else
        printf '  npm package cache: no eligible system-drive target\n'
    fi
    if (( EUID != 0 )) && have go && target=$(go_command env GOCACHE 2>/dev/null) &&
        go_cache_target "$target"; then
        go_cache=$target
        show_size 'Go build cache' "$go_cache"
    else
        printf '  Go build cache: no eligible system-drive target\n'
    fi
    if [[ ${distro:-} == omarchy ]]; then
        if config=$(timeout 5s pacman-conf CacheDir 2>/dev/null) && [[ -n "$config" ]]; then
            while IFS= read -r target; do
                [[ "$target" == /* ]] || continue
                usage='outside the system drive or unverified'
                if on_system_drive "$target"; then
                    usage='on the system drive'
                fi
                show_size "Pacman cache $target ($usage, report only)" "$target"
            done <<< "$config"
        else
            printf '  Pacman cache locations: unavailable\n'
        fi
    elif [[ -n "$dnf" ]] &&
        config=$(LC_ALL=C timeout 8s "$dnf" "--setopt=logdir=$dnf_state" \
            "--setopt=cachedir=$dnf_state/cache" --no-plugins --dump-main-config 2>/dev/null) &&
        target=$(sed -nE 's/^system_cachedir[[:space:]]*=[[:space:]]*(.*)$/\1/p' <<< "$config") &&
        system_package_target "$target"; then
        package_cache=$target
        printf '  Fedora: clean downloaded packages via DNF (%s)\n' "$package_cache"
        show_size 'Fedora package-manager cache (includes metadata)' "$package_cache"
    else
        printf '  Fedora downloaded packages: no eligible system-drive target\n'
    fi
    if (( include_t3 )); then
        if (( EUID != 0 )) && have lsof && on_system_drive "$HOME/.local/opt/t3code/releases" &&
            t3_targets=$(t3_releases plan); then
            if [[ -n "$t3_targets" ]]; then
                while IFS= read -r name; do
                    show_size "T3 Code release $name" "$HOME/.local/opt/t3code/releases/$name"
                done <<< "$t3_targets"
            else
                printf '  T3 Code releases: none eligible\n'
            fi
        else
            printf '  T3 Code releases: no verified system-drive target\n'
        fi
    fi
    if (( include_docker )); then
        if docker_cache_eligible; then
            docker_ready=1
            printf '  Docker: prune unused build cache older than 7 days on the local default builder\n'
            if usage=$(LC_ALL=C docker_local buildx du --builder default 2>/dev/null); then
                awk '/^Reclaimable:/ {size=$2}
                     /^Total:/ && $2=="0B" {size=$2}
                     END {print "  Docker reclaimable build cache (all ages): " (size != "" ? size : "unavailable")}' <<< "$usage"
            else
                printf '  Docker reclaimable build cache (all ages): unavailable\n'
            fi
        else
            printf '  Docker build cache: no verified local system-drive builder\n'
        fi
    fi
}

run_system_tasks() {
    local firewall_details=$1 cache=$2 status=0
    local -a sudo_command=(sudo)

    if [[ -n "$cache" ]] &&
        { [[ ${distro:-} == omarchy ]] || ! system_package_target "$cache"; }; then
        warn 'Fedora package cache is no longer eligible.'
        cache=
        status=1
    fi
    local firewall_tool=firewall-cmd
    if [[ ${distro:-} == omarchy ]]; then
        firewall_tool=ufw
    fi
    if (( firewall_details )) && ! have "$firewall_tool"; then
        warn "Detailed firewall rules unavailable ($firewall_tool missing)."
        firewall_details=0
        status=1
    fi
    if (( ! firewall_details )) && [[ -z "$cache" ]]; then
        return "$status"
    fi
    if ! have sudo; then
        warn 'System maintenance requires sudo.'
        return 1
    fi
    if (( yes )) || [[ ! -t 0 ]] || ! ( : </dev/tty ) 2>/dev/null; then
        sudo_command+=(-n)
    fi

    if (( firewall_details )) && [[ "$firewall_tool" == ufw ]]; then
        printf '\nDetailed UFW status\n'
        "${sudo_command[@]}" -- /usr/bin/timeout 15s /usr/bin/ufw status verbose || status=1
    elif [[ -n "$cache" ]]; then
        # Send only fixed system commands through sudo. Keep all user cleanup
        # in the invoking process, and do not depend on sudo timestamp caching.
        # shellcheck disable=SC2016
        "${sudo_command[@]}" -- /usr/bin/bash -p -c '
            PATH=/usr/sbin:/usr/bin
            status=0
            if (( $1 )); then
                printf "\nDetailed firewall rules\n"
                /usr/bin/timeout 15s /usr/bin/firewall-cmd --list-all-zones || status=1
            fi
            if [[ -e /system-update || -L /system-update ||
                -e /etc/system-update || -L /etc/system-update ]]; then
                printf "Warning: Fedora package cache skipped during a staged update.\n" >&2
                status=1
            elif /usr/bin/dnf5 --no-plugins --setopt=cachedir=/var/cache/libdnf5 \
                --setopt=system_cachedir=/var/cache/libdnf5 clean packages; then
                printf "  Cleaned Fedora downloaded packages\n"
            else
                status=1
            fi
            exit "$status"
        ' maintenance-system-tasks "$firewall_details" || status=1
    else
        printf '\nDetailed firewall rules\n'
        "${sudo_command[@]}" -- /usr/bin/timeout 15s /usr/bin/firewall-cmd --list-all-zones || status=1
    fi
    if (( status )); then
        warn 'One or more requested system tasks failed or were unavailable.'
    fi
    return "$status"
}

run_cleanup() {
    local failures=0

    if [[ -n "$npm_cache" ]]; then
        if npm_cache_target "$npm_cache" &&
            npm_command --cache "$npm_cache" cache clean --force; then
            printf '  Cleaned npm package cache\n'
        else
            warn 'npm package cache cleanup failed or the target changed.'
            failures=1
        fi
    fi
    if [[ -n "$go_cache" ]]; then
        if go_cache_target "$go_cache" &&
            (
                # GOFLAGS can enable additional clean actions such as -modcache.
                export GOCACHE="$go_cache" GOENV=off GOFLAGS='' GOWORK=off
                go_command clean -cache
            ); then
            printf '  Cleaned Go build cache\n'
        else
            warn 'Go build cache cleanup failed or the target changed.'
            failures=1
        fi
    fi
    run_system_tasks "${include_firewall_details:-0}" "$package_cache" || failures=1
    if [[ -n "$t3_targets" ]]; then
        if ! on_system_drive "$HOME/.local/opt/t3code/releases" ||
            ! t3_releases apply "$t3_targets"; then
            warn 'T3 Code cleanup did not complete.'
            failures=1
        fi
    fi
    if (( docker_ready )); then
        if ! docker_cache_eligible ||
            ! "${docker_bin:-docker}" --context default buildx prune --builder default --filter 'until=168h' --force; then
            warn 'Docker build cache cleanup failed or the builder changed.'
            failures=1
        fi
    fi
    return "$failures"
}

main() {
    local tool before after status=0 answer docker_bin=docker
    parse_args "$@" || return "$?"
    if (( apply && ! dry_run && EUID == 0 )); then
        warn 'Run cleanup as your normal user. The Fedora package-cache step invokes sudo.'
        return 2
    fi
    for tool in python3 findmnt find df du realpath timeout numfmt mktemp; do
        if ! have "$tool"; then
            warn "Required command unavailable: $tool"
            return 2
        fi
    done
    root_key=$(filesystem_key /) || root_key=
    distro=$(sed -nE 's/^ID="?([a-z0-9_-]+)"?$/\1/p' /etc/os-release 2>/dev/null)
    if [[ "$distro" == omarchy ]]; then
        docker_bin=/usr/bin/docker
    fi
    dnf=
    if [[ "$distro" == fedora && -x /usr/bin/dnf5 ]]; then
        if dnf_state=$(mktemp -d --tmpdir maintenance.dnf.XXXXXXXX); then
            dnf=/usr/bin/dnf5
            trap 'rm -rf -- "$dnf_state"' EXIT
        else
            warn 'Could not create temporary storage for DNF diagnostics.'
        fi
    fi

    printf 'Mounted local filesystems (warning below 10%% available)\n'
    disk_report || warn 'Mounted filesystem inventory failed.'
    printf '\nLarge system-drive directories\n'
    show_large_directories
    health_report
    firewall_report
    collect_cleanup

    if (( dry_run )); then
        if (( include_firewall_details )); then
            printf '\nDry run: detailed firewall rules would use sudo.\n'
        fi
        printf '\nReport only. No cleanup run.\n'
        return
    fi
    if (( ! apply )); then
        run_system_tasks "$include_firewall_details" '' || status=$?
        printf '\nReport only. No cleanup run.\n'
        return "$status"
    fi
    if [[ -z "$npm_cache$go_cache$package_cache$t3_targets" ]] && (( ! docker_ready )); then
        run_system_tasks "$include_firewall_details" '' || status=$?
        printf '\nNo eligible cleanup targets.\n'
        return "$status"
    fi
    if (( ! yes )); then
        if [[ ! -t 0 ]]; then
            warn 'Cleanup requires an interactive confirmation or --yes.'
            return 2
        fi
        read -r -p 'Apply the listed cleanup? [y/N] ' answer
        if [[ "$answer" != [yY] && "$answer" != [yY][eE][sS] ]]; then
            printf 'Cleanup cancelled.\n'
            return
        fi
    fi

    before=$(free_bytes) || before=
    printf '\nApplying cleanup\n'
    run_cleanup || status=$?
    after=$(free_bytes) || after=
    if [[ -n "$before" && -n "$after" ]]; then
        printf 'Available on /: %s before, %s after (%s bytes net change).\n' \
            "$(numfmt --to=iec-i "$before")" "$(numfmt --to=iec-i "$after")" "$((after - before))"
    else
        printf 'Available space change on /: unavailable\n'
    fi
    return "$status"
}

if [[ "${BASH_SOURCE[0]}" == "$0" ]]; then
    main "$@"
fi
