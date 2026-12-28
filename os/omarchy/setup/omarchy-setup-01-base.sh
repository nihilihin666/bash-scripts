#!/usr/bin/env bash
# Add everyday apps and preferences after installing Omarchy.

usage() {
  cat <<HELP
Usage: $0 [--dry-run]

Install missing KeePassXC and browsers, offer optional apps, and configure Omarchy
to start the screensaver after 30 minutes idle and lock after 40 minutes idle.
Keep Omarchy's managed browser theme policies off with a systemd watch.
Offer to make native Helium the default browser and choose the default file manager.
Install Micro if needed and make it the default for Omarchy editing and Markdown.
Install GIMP and Krita if missing, and offer Kdenlive.
Offer Blender and verify its CLI and background Python API (bpy) when installed.
Offer Gwenview and an option to make it the default for common images.
Install Geany if missing, and offer qBittorrent and Signal Desktop.
Install smartmontools for drive-health diagnostics if missing.
Install Midnight Commander (mc) if missing.
Exclude commands starting with a space from Bash history via ~/.bashrc.
Disable Caps Lock in Hyprland and retain both-Alts layout switching.
Enable click-to-focus in Hyprland.
Offer to replace Super+W with a workspace launcher (default No).
It waits for Helium before opening ChatGPT and rechecks window placement.
It places Kitty on workspace 4 and leaves the Super+Backtick console alone.
Optionally configure the keypad at Plymouth disk unlock. Run as your normal user.

  --dry-run   Show planned changes without prompting or writing.
  -h, --help  Show this help.

Use native packages for KeePassXC browser integration. Existing Flatpak copies
are kept, and a native copy is offered before installing alongside one.
Enable KeePassXC browser integration and pair the extension in each profile.
The disk-unlock keypad change requires confirmation and sudo to rebuild the
Limine boot image. See README.md for browser setup and recovery.
HELP
}

require_omarchy() {
  if (( EUID == 0 )); then
    printf 'Run this script as your normal Omarchy user.\n' >&2
    return 1
  fi
  if ! grep -Eq '^ID=("omarchy"|omarchy)$' /etc/os-release; then
    printf 'This script requires Omarchy.\n' >&2
    return 1
  fi
  local dependency
  for dependency in omarchy pacman python3; do
    if ! command -v "$dependency" >/dev/null 2>&1; then
      printf 'Required command is missing: %s\n' "$dependency" >&2
      return 1
    fi
  done
}

package_installed() {
  local package
  for package in "$@"; do
    if pacman -Qq -- "$package" >/dev/null 2>&1; then
      return 0
    fi
  done
  return 1
}

ask_yes() {
  local answer separator=' '
  [[ "$1" == *$'\n' ]] && separator=''
  printf '%s%s[y/N] ' "$1" "$separator" >&2
  read -r answer && [[ "${answer,,}" == y || "${answer,,}" == yes ]]
}

ensure_app() {
  local name=$1 flatpak_id=$2 installer=$3 package=$4
  shift 4
  if package_installed "$package" "$@"; then
    printf '[skip] %s is already installed.\n' "$name"
    return 0
  fi

  local flatpak_installed=0
  if command -v flatpak >/dev/null 2>&1 && flatpak info "$flatpak_id" >/dev/null 2>&1; then
    flatpak_installed=1
    printf '[found] %s is installed as a Flatpak.\n' "$name"
  fi
  if (( dry_run )); then
    if (( flatpak_installed )); then
      printf '[plan] Ask whether to install native %s alongside its Flatpak.\n' "$name"
    else
      printf '[plan] Install native %s.\n' "$name"
    fi
    return 0
  fi
  if (( flatpak_installed )) && ! ask_yes "Install native $name alongside its Flatpak for browser integration?"; then
    printf '[skip] Keeping the %s Flatpak.\n' "$name"
    return 0
  fi

  local -a install_command=(omarchy pkg add "$package")
  if [[ -n "$installer" ]]; then
    install_command=(omarchy install browser "$installer")
  fi
  if ! "${install_command[@]}" || ! package_installed "$package" "$@"; then
    printf '[failed] %s installation.\n' "$name" >&2
    return 1
  fi
  printf '[done] Installed %s.\n' "$name"
}

offer_helium_default() {
  package_installed helium-browser-bin helium-browser || return 0
  local state_dir="${XDG_STATE_HOME:-$HOME/.local/state}/bash-scripts"
  local current answer
  local -a settings=(env -u BROWSER XDG_CURRENT_DESKTOP= xdg-settings)
  if ! current=$("${settings[@]}" get default-web-browser); then
    printf '[failed] Could not query the default browser.\n' >&2
    return 1
  fi
  if [[ "$current" == helium.desktop ]]; then
    printf '[skip] Helium is already the default browser.\n'
    return 0
  fi
  if [[ -f "$state_dir/helium-default-answered" ]]; then
    printf '[skip] The Helium default-browser prompt was already answered.\n'
    return 0
  fi
  if (( dry_run )); then
    printf '[plan] Ask whether to set Helium as the default browser (default No).\n'
    return 0
  fi
  printf 'Set Helium as the default browser? [y/N] ' >&2
  read -r answer || return 0
  if [[ "${answer,,}" == y || "${answer,,}" == yes ]]; then
    if ! "${settings[@]}" set default-web-browser helium.desktop; then
      printf '[failed] Could not set Helium as the default browser.\n' >&2
      return 1
    fi
    printf '[done] Set Helium as the default browser.\n'
  fi
  mkdir -p -- "$state_dir" && touch -- "$state_dir/helium-default-answered"
}

configure_micro_editor() (
  local current editor stage backup=''
  if (( dry_run )); then
    if ! command -v micro >/dev/null 2>&1; then
      printf '[plan] Install Micro with omarchy pkg add micro.\n'
    fi
    printf '[plan] Set Micro as the default Omarchy editor if needed.\n'
    return 0
  fi

  if ! command -v micro >/dev/null 2>&1; then
    if ! omarchy pkg add micro || ! command -v micro >/dev/null 2>&1; then
      printf '[failed] Micro installation.\n' >&2
      return 1
    fi
  fi
  current=$(omarchy default editor) || return 1
  if [[ "$current" == micro ]]; then
    printf '[skip] Micro is already the default Omarchy editor.\n'
    return 0
  fi

  editor=$(realpath -m -- "$HOME/.local/state/omarchy/defaults/editor") || return 1
  if [[ -e "$editor" && ! -f "$editor" ]]; then
    printf '[failed] Expected a regular editor state file: %s\n' "$editor" >&2
    return 1
  fi
  mkdir -p -- "${editor%/*}" || return 1
  stage=$(mktemp -- "$editor.tmp.XXXXXX") || return 1
  trap 'rm -f -- "$stage"' EXIT
  if [[ -f "$editor" ]]; then
    backup=$(mktemp -- "$editor.backup-XXXXXX") || return 1
    cp -p -- "$editor" "$backup" || return 1
    printf '[backup] %s\n' "$backup"
    chmod --reference="$editor" -- "$stage" || return 1
  fi
  printf '%s\n' micro > "$stage" && mv -T -- "$stage" "$editor" || return 1
  if ! current=$(omarchy default editor) || [[ "$current" != micro ]]; then
    printf '[failed] Could not verify Micro as the default. Restoring the previous editor setting.\n' >&2
    if [[ -n "$backup" ]]; then
      cp -p -- "$backup" "$stage" && mv -T -- "$stage" "$editor"
    else
      rm -- "$editor"
    fi
    return 1
  fi
  printf '[done] Set Micro as the default Omarchy editor.\n'
)

configure_micro_markdown() (
  local apps="${XDG_DATA_HOME:-$HOME/.local/share}/applications"
  local id=micro-omarchy.desktop current stage backup
  local entry="$apps/$id"
  if (( dry_run )); then
    printf '[plan] Register Micro (Omarchy) and make it the default for Markdown.\n'
    return 0
  fi

  current=$(xdg-mime query default text/markdown) || return 1
  if [[ -L "$entry" || ( -e "$entry" && ! -f "$entry" ) ]]; then
    printf '[failed] Expected a regular launcher file: %s\n' "$entry" >&2
    return 1
  fi
  mkdir -p -- "$apps" || return 1
  stage=$(mktemp -- "$apps/.micro-omarchy.XXXXXX") || return 1
  trap 'rm -f -- "$stage"' EXIT
  cat > "$stage" <<'DESKTOP' || return 1
[Desktop Entry]
Type=Application
Name=Micro (Omarchy)
Icon=micro
Exec=/usr/bin/omarchy launch tui micro -- %F
Terminal=false
MimeType=text/markdown;text/plain;
DESKTOP
  if ! cmp -s -- "$stage" "$entry"; then
    if [[ -f "$entry" ]]; then
      backup=$(mktemp -- "$entry.backup-XXXXXX") || return 1
      cp -p -- "$entry" "$backup" || return 1
      printf '[backup] %s\n' "$backup"
    fi
    chmod 0644 -- "$stage" && mv -T -- "$stage" "$entry" || return 1
  fi
  update-desktop-database "$apps" || return 1
  if [[ "$current" != "$id" ]]; then
    printf 'Previous Markdown handler: %s\n' "${current:-none}"
    if ! xdg-mime default "$id" text/markdown ||
      [[ $(xdg-mime query default text/markdown) != "$id" ]]; then
      printf '[failed] Could not verify Micro (Omarchy) as the Markdown default.\n' >&2
      return 1
    fi
  fi
  printf '[done] Micro (Omarchy) is the default for Markdown.\n'
)

offer_gwenview_default() {
  local desktop=org.kde.gwenview.desktop mime
  local -a types=(image/jpeg image/png image/webp image/gif) pending=()
  if (( dry_run )); then
    printf '[plan] If Gwenview is installed, offer to make it the default for JPEG, PNG, WebP, and GIF.\n'
    return 0
  fi
  command -v gwenview >/dev/null 2>&1 || package_installed gwenview || return 0
  local current
  for mime in "${types[@]}"; do
    current=$(xdg-mime query default "$mime") || return 1
    [[ "$current" == "$desktop" ]] || pending+=("$mime")
  done
  (( ${#pending[@]} )) || return 0
  ask_yes 'Make Gwenview the default image viewer for JPEG, PNG, WebP, and GIF?' || return 0
  xdg-mime default "$desktop" "${pending[@]}" || return 1
  for mime in "${pending[@]}"; do
    if [[ $(xdg-mime query default "$mime") != "$desktop" ]]; then
      printf '[failed] Could not verify Gwenview as the default for %s.\n' "$mime" >&2
      return 1
    fi
  done
  printf '[done] Gwenview is the default for JPEG, PNG, WebP, and GIF.\n'
}

ensure_desktop_package() {
  local name=$1 package=$2 prompt=${3:-} executable=${4:-$2}
  if command -v "$executable" >/dev/null 2>&1 || package_installed "$package"; then
    printf '[skip] %s is already installed.\n' "$name"
  elif (( dry_run )); then
    if [[ -n "$prompt" ]]; then
      printf '[plan] Ask whether to install %s (default No).\n' "$name"
    else
      printf '[plan] Install %s.\n' "$name"
    fi
  elif [[ -z "$prompt" ]] || ask_yes "$prompt"; then
    if ! omarchy pkg add "$package" || ! package_installed "$package"; then
      printf '[failed] %s installation.\n' "$name" >&2
      return 1
    fi
    printf '[done] Installed %s.\n' "$name"
  else
    printf '[skip] %s was declined.\n' "$name"
  fi
}

offer_blender() {
  ensure_desktop_package Blender blender 'Install Blender?' || return 1
  (( dry_run )) && return 0
  command -v blender >/dev/null 2>&1 || package_installed blender || return 0

  if ! blender --version; then
    printf '[failed] Blender command-line check (blender --version).\n' >&2
    return 1
  fi
  if ! blender --background --factory-startup --python-exit-code 1 \
      --python-expr 'import bpy; print(bpy.app.version_string)'; then
    printf '[failed] Blender background Python and bpy check.\n' >&2
    return 1
  fi
  printf '[done] Verified Blender CLI, background Python and bpy.\n'
}

offer_default_file_manager() {
  local binding="${XDG_CONFIG_HOME:-$HOME/.config}/hypr/bindings.lua"
  local -a names=(Nautilus Dolphin 'Double Commander')
  local -a ids=(org.gnome.Nautilus.desktop org.kde.dolphin.desktop doublecmd.desktop)
  local -a roots available=()
  local data_root index selection current custom
  # Resolve HOME when the shortcut runs in the user's session.
  # shellcheck disable=SC2016
  local override='o.rebind("SUPER + SHIFT + F", "File manager", { launch = '\''xdg-open "$HOME"'\'' })'
  IFS=: read -ra roots <<< "${XDG_DATA_DIRS:-/usr/local/share:/usr/share}"
  roots=("${XDG_DATA_HOME:-$HOME/.local/share}" "${roots[@]}")

  if (( dry_run )); then
    printf '[plan] Offer installed file managers and bind Super + Shift + F to the folder default if selected.\n'
    return 0
  fi
  if ! command -v xdg-mime >/dev/null 2>&1 || ! command -v xdg-open >/dev/null 2>&1; then
    printf '[failed] File manager selection requires xdg-mime and xdg-open.\n' >&2
    return 1
  fi
  current=$(xdg-mime query default inode/directory) || return 1
  printf 'Current folder default: %s\n' "${current:-none}" >&2
  for index in "${!ids[@]}"; do
    available[index]=0
    for data_root in "${roots[@]}"; do
      if [[ -n "$data_root" && -f "$data_root/applications/${ids[index]}" ]]; then
        available[index]=1
        break
      fi
    done
    if (( available[index] )); then
      printf '  %s. %s\n' "$((index + 1))" "${names[index]}" >&2
    else
      printf '  %s. %s (unavailable)\n' "$((index + 1))" "${names[index]}" >&2
    fi
  done
  while :; do
    printf 'Set the default file manager and make Super + Shift + F follow it [1-3, Enter to skip]: ' >&2
    read -r selection || return 0
    case "$selection" in
      '') return 0 ;;
      1|2|3)
        index=$((selection - 1))
        if (( available[index] )); then
          break
        fi
        ;;
    esac
    printf 'Choose an installed file manager or press Enter to skip.\n' >&2
  done

  if [[ -f "$binding" ]] && ! grep -Fxq -- "$override" "$binding"; then
    custom=$(grep -Ei '^[[:space:]]*[^[:space:]-].*SUPER[[:space:]]*\+[[:space:]]*SHIFT[[:space:]]*\+[[:space:]]*F[[:space:]]*["'\'']' "$binding" || true)
    if [[ -n "$custom" ]]; then
      printf 'Existing Super + Shift + F customization in %s:\n%s\n' "$binding" "$custom" >&2
      ask_yes 'Override this shortcut?' || return 0
    fi
  fi

  apply_default_file_manager "${ids[index]}" "$current" "$binding" "$override"
}

apply_default_file_manager() {
  python3 - "$@" <<'PYTHON'
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile


def snapshot(path):
    if path.exists():
        if not path.is_file():
            raise ValueError(f"{path} must be a regular file")
        return path.read_bytes()
    return None


def replace(path, contents):
    if contents is None:
        path.unlink(missing_ok=True)
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as file:
        temporary = Path(file.name)
        try:
            file.write(contents)
            file.flush()
            if path.exists():
                shutil.copymode(path, temporary)
            os.replace(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)


def run(*args, capture=False, env=None):
    return subprocess.run(args, check=True, text=True, capture_output=capture, env=env)


def validate_bindings():
    if os.environ.get("HYPRLAND_INSTANCE_SIGNATURE"):
        run("hyprctl", "reload")
        errors = run("hyprctl", "configerrors", capture=True).stdout.strip()
        if errors:
            raise ValueError(errors)
    else:
        run("Hyprland", "--verify-config")


desktop, current, filename, override = sys.argv[1:]
config_home = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
binding = Path(filename).resolve()
mimeapps = (config_home / "mimeapps.list").resolve()
override = override.encode()
original = mime_original = None
binding_changed = mime_changed = False
try:
    original = snapshot(binding)
    mime_original = snapshot(mimeapps)
    if desktop != current:
        mime_changed = True
        # Select xdg-mime's generic writer so rollback covers its only output file.
        generic_env = dict(os.environ, XDG_CURRENT_DESKTOP="Hyprland")
        generic_env.pop("DE", None)
        run("xdg-mime", "default", desktop, "inode/directory", env=generic_env)
        if run("xdg-mime", "query", "default", "inode/directory", capture=True).stdout.strip() != desktop:
            raise ValueError("the new folder default could not be verified")
    if override not in (original or b"").splitlines():
        content = original or b""
        if original is not None:
            with tempfile.NamedTemporaryFile(dir=binding.parent, prefix=f"{binding.name}.backup-",
                                             delete=False) as backup:
                backup.write(original)
            print(f"[backup] {backup.name}")
        replace(binding, content + (b"\n" if content else b"") + override + b"\n")
        binding_changed = True
        validate_bindings()
except (OSError, ValueError, RuntimeError, subprocess.CalledProcessError) as error:
    print(f"[failed] Default file manager: {error}", file=sys.stderr)
    for changed, path, previous in (
        (binding_changed, binding, original),
        (mime_changed, mimeapps, mime_original),
    ):
        if changed:
            try:
                replace(path, previous)
            except OSError as rollback_error:
                print(f"[failed] Could not restore {path}: {rollback_error}", file=sys.stderr)
    if binding_changed and os.environ.get("HYPRLAND_INSTANCE_SIGNATURE"):
        try:
            run("hyprctl", "reload")
        except (OSError, subprocess.CalledProcessError) as reload_error:
            print(f"[failed] Could not reload restored bindings: {reload_error}", file=sys.stderr)
    sys.exit(1)
print(f"[done] Folder default is {desktop}. Super + Shift + F follows it.")
PYTHON
}

browser_theme_policy_cleaner() {
  cat <<'PYTHON'
import json
from pathlib import Path
import re
import sys

preview = sys.argv[1] == "1"
failed = False
for filename in sys.argv[2:]:
    path = Path(filename)
    try:
        if not path.exists() and not path.is_symlink():
            continue
        if path.resolve() != path or not path.is_file():
            raise ValueError("expected a regular policy file without symlinks")
        policy = json.loads(path.read_bytes())
        # Omarchy generates this dedicated file. Preserve custom policy files.
        if (not isinstance(policy, dict)
            or set(policy) != {"BrowserThemeColor", "BrowserColorScheme"}
            or policy["BrowserColorScheme"] != "device"
            or not isinstance(policy["BrowserThemeColor"], str)
            or not re.fullmatch(r"#[0-9a-fA-F]{6}", policy["BrowserThemeColor"])):
            raise ValueError("does not match Omarchy's generated theme policy")
        if preview:
            print(f"[plan] Remove managed browser theme policy: {path}")
        else:
            path.unlink()
            print(f"[done] Removed managed browser theme policy: {path}")
    except FileNotFoundError:
        continue
    except (OSError, ValueError, RuntimeError) as error:
        print(f"[failed] Browser theme policy {path}: {error}", file=sys.stderr)
        failed = True
sys.exit(int(failed))
PYTHON
}

keep_browser_theme_policies_off() (
  local name=bash-scripts-browser-theme-policy
  local helper=/etc/bash-scripts/remove-browser-theme-policies.py
  if (( dry_run )); then
    printf '[plan] Enable a systemd watch to keep Omarchy browser theme policies off.\n'
    browser_theme_policy_cleaner | python3 - 1 "$@"
    return
  fi

  local stage path
  stage=$(mktemp -d) || return 1
  trap 'rm -rf -- "$stage"' EXIT
  browser_theme_policy_cleaner > "$stage/cleaner.py" || return 1
  {
    printf '[Unit]\nDescription=Watch for Omarchy browser theme policies\n\n[Path]\n'
    for path in "$@"; do
      printf 'PathChanged=%s\n' "$path"
    done
    printf '\n[Install]\nWantedBy=multi-user.target\n'
  } > "$stage/$name.path" || return 1
  {
    printf '[Unit]\nDescription=Remove generated Omarchy browser theme policies\n\n'
    printf '[Service]\nType=oneshot\nExecStart=/usr/bin/python3 %s 0' "$helper"
    printf ' %s' "$@"
    printf '\n\n[Install]\nWantedBy=multi-user.target\n'
  } > "$stage/$name.service" || return 1

  sudo install -D -m 0644 -- "$stage/cleaner.py" "$helper" &&
    sudo install -m 0644 -t /etc/systemd/system -- "$stage/$name.path" "$stage/$name.service" &&
    sudo systemctl daemon-reload &&
    sudo systemctl enable --now "$name.path" "$name.service" || return 1
  printf '[done] Omarchy browser theme policy cleanup is active.\n'
)

verify_hyprland_input() {
  if [[ -z "${HYPRLAND_INSTANCE_SIGNATURE:-}" ]]; then
    Hyprland --verify-config
    return
  fi
  local errors options focus
  hyprctl reload || return 1
  errors=$(hyprctl configerrors) || return 1
  if [[ -n "$errors" ]]; then
    printf '%s\n' "$errors" >&2
    return 1
  fi
  options=$(hyprctl getoption input:kb_options | sed -n 's/^str: //p')
  [[ ",$options," == *,caps:none,* && ",$options," == *,grp:alts_toggle,* ]] || return 1
  focus=$(hyprctl getoption input:follow_mouse) || return 1
  grep -Fxq 'int: 0' <<< "$focus" || return 1
  focus=$(hyprctl getoption input:float_switch_override_focus) || return 1
  grep -Fxq 'int: 0' <<< "$focus"
}

configure_keyboard_options() (
  local input="${XDG_CONFIG_HOME:-$HOME/.config}/hypr/input.lua"
  local marker='-- bash-scripts: disable Caps Lock, retain both-Alts layout switching'
  local focus_override='hl.config({ input = { follow_mouse = 0, float_switch_override_focus = 0 } }) -- bash-scripts: click-to-focus'
  local stage backup=''
  local keyboard_configured=0 focus_configured=0
  if (( dry_run )); then
    printf '[plan] Enable click-to-focus, disable Caps Lock, and keep both-Alts layout switching in %s.\n' "$input"
    return 0
  fi
  input=$(realpath -m -- "$input") || return 1
  if [[ -e "$input" && ! -f "$input" ]]; then
    printf '[failed] Expected a regular input config: %s\n' "$input" >&2
    return 1
  fi
  if [[ -f "$input" ]]; then
    if grep -Fxq -- "$marker" "$input"; then keyboard_configured=1; fi
    if grep -Fxq -- "$focus_override" "$input"; then focus_configured=1; fi
  fi
  if (( keyboard_configured && focus_configured )); then
    printf '[skip] The Hyprland input overrides are already in place.\n'
    return 0
  fi
  mkdir -p -- "${input%/*}" || return 1
  stage=$(mktemp -- "$input.tmp.XXXXXX") || return 1
  trap 'rm -f -- "$stage"' EXIT
  if [[ -f "$input" ]]; then
    backup=$(mktemp -- "$input.backup-XXXXXX") || return 1
    cp -p -- "$input" "$backup" && cp -p -- "$input" "$stage" || return 1
    printf '[backup] %s\n' "$backup"
  fi
  if (( ! keyboard_configured )); then
    printf '\n%s\n' "$marker" >> "$stage" || return 1
    cat >> "$stage" <<'LUA' || return 1
do
  local options = {}
  for raw_option in (hl.get_config("input.kb_options") or ""):gmatch("[^,]+") do
    local option = raw_option:match("^%s*(.-)%s*$")
    local family, name = option:match("^([^:]+):(.*)$")
    local uses_caps = family == "caps" or (family ~= "grp_led" and name and name:find("caps", 1, true))
    if option ~= "" and not uses_caps and option ~= "grp:alts_toggle" then
      options[#options + 1] = option
    end
  end
  options[#options + 1] = "caps:none"
  options[#options + 1] = "grp:alts_toggle"
  hl.config({ input = { kb_options = table.concat(options, ",") } })
end
LUA
  fi
  if (( ! focus_configured )); then
    sed -i '/^hl\.config({ input = { follow_mouse = 0 } }) -- bash-scripts: click-to-focus$/d' "$stage" || return 1
    printf '\n%s\n' "$focus_override" >> "$stage" || return 1
  fi
  mv -T -- "$stage" "$input" || return 1
  if ! verify_hyprland_input; then
    printf '[failed] Could not verify the Hyprland input settings. Restoring the previous config.\n' >&2
    if [[ -n "$backup" ]]; then
      cp -p -- "$backup" "$stage" && mv -T -- "$stage" "$input" || return 1
    else
      rm -- "$input" || return 1
    fi
    if [[ -n "${HYPRLAND_INSTANCE_SIGNATURE:-}" ]]; then
      hyprctl reload || return 1
    fi
    return 1
  fi
  printf '[done] Enabled click-to-focus, disabled Caps Lock, and kept both-Alts layout switching.\n'
)

configure_idle_timers() {
  # Omarchy Shell reads this path even when XDG_CONFIG_HOME is set.
  local config="$HOME/.config/omarchy/shell.json"
  local defaults="${OMARCHY_PATH:-/usr/share/omarchy}/config/omarchy/shell.json"
  python3 - "$dry_run" "$config" "$defaults" <<'PYTHON'
import fcntl
import json
import os
from pathlib import Path
import stat
import sys
import tempfile


def invalid_constant(value):
    raise ValueError(f"{value} is not valid JSON")


def unique_object(entries):
    settings = {}
    for key, value in entries:
        if key in settings:
            raise ValueError(f"duplicate JSON key {key!r}")
        settings[key] = value
    return settings


def setup_lock(config, defaults, preview):
    exists = config.exists()
    source = config if exists else defaults
    if not source.is_file():
        raise ValueError(f"expected a regular file at {source}")
    original = source.read_bytes()
    settings = json.loads(original, parse_constant=invalid_constant, object_pairs_hook=unique_object)
    if not isinstance(settings, dict):
        raise ValueError(f"{source} must contain a JSON object")
    if type(settings.get("version")) not in (int, float) or settings["version"] != 1:
        raise ValueError(f"{source} must specify Omarchy Shell config version 1")
    idle = settings.setdefault("idle", {})
    if not isinstance(idle, dict):
        raise ValueError(f"{source} must have an idle object")

    timers = {"screensaver": 1800, "lock": 2400}
    if exists and all(type(idle.get(key)) is int and idle[key] == value
                      for key, value in timers.items()):
        print("[skip] Idle timers are already set (screensaver: 30 minutes, lock: 40 minutes).")
        return
    idle.update(timers)
    updated = (json.dumps(settings, indent=2, ensure_ascii=False, allow_nan=False) + "\n").encode()
    if preview:
        action = "Update" if exists else "Create from the packaged defaults"
        print(f"[plan] {action}: {config} (screensaver: 30 minutes idle, lock: 40 minutes idle).")
        return

    temporary = None
    try:
        with tempfile.NamedTemporaryFile(dir=config.parent, prefix=".shell-", delete=False) as output:
            temporary = Path(output.name)
            if exists:
                os.fchmod(output.fileno(), stat.S_IMODE(config.stat().st_mode))
            output.write(updated)
        if exists:
            with tempfile.NamedTemporaryFile(
                dir=config.parent, prefix=f"{config.name}.backup-", delete=False
            ) as backup:
                backup.write(original)
            print(f"[backup] {backup.name}")
        os.replace(temporary, config)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
    print(f"[done] Set screensaver to 30 minutes idle and lock to 40 minutes idle in {config}.")


preview = sys.argv[1] == "1"
requested = Path(sys.argv[2])
defaults = Path(sys.argv[3])
try:
    # Preserve user-managed symlinks to an existing config file.
    config = requested.resolve(strict=True) if requested.is_symlink() else requested.resolve()
    if preview:
        setup_lock(config, defaults, preview)
    else:
        config.parent.mkdir(parents=True, exist_ok=True)
        directory = os.open(config.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            fcntl.flock(directory, fcntl.LOCK_EX)
            setup_lock(config, defaults, preview)
        finally:
            os.close(directory)
except (OSError, RuntimeError, ValueError) as error:
    print(f"[failed] Idle timer settings: {error}", file=sys.stderr)
    sys.exit(1)
PYTHON
}

plymouth_keypad_config() {
  local mode=$1 config=$2
  local -a runner=(python3)
  if [[ "$mode" == apply ]]; then
    runner=(sudo python3)
  fi
  "${runner[@]}" - "$mode" "$config" <<'PYTHON'
import fcntl
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
import tempfile


def updated_config(original):
    lines = original.splitlines(keepends=True)
    assignments = [index for index, line in enumerate(lines)
                   if re.match(rb"^\s*XKBOPTIONS\s*=", line)]
    if not assignments:
        separator = b"" if not original or original.endswith(b"\n") else b"\n"
        return original + separator + b"XKBOPTIONS=numpad:mac\n"
    if len(assignments) != 1:
        raise ValueError("multiple XKBOPTIONS assignments")

    index = assignments[0]
    line = lines[index]
    match = re.fullmatch(
        rb"""[ \t]*XKBOPTIONS[ \t]*=[ \t]*(["']?)([\w:.,+\-]*)\1[ \t]*(?:\#[^\r\n]*)?(?:\r?\n)?""",
        line,
    )
    if not match:
        raise ValueError("unsupported XKBOPTIONS syntax")

    options = match[2].split(b",") if match[2] else []
    if any(option.startswith(b"numpad:") and option != b"numpad:mac" for option in options):
        print("[skip] A different numpad option is configured in XKBOPTIONS.")
        return None
    if b"numpad:mac" in options:
        print("[skip] XKBOPTIONS already includes numpad:mac.")
        return None
    start, end = match.span(2)
    lines[index] = line[:start] + b",".join([*options, b"numpad:mac"]) + line[end:]
    return b"".join(lines)


def rebuild(tool):
    try:
        return subprocess.run([tool], stdin=subprocess.DEVNULL).returncode == 0
    except (OSError, KeyboardInterrupt) as error:
        print(f"Boot image rebuild interrupted or unavailable: {error}", file=sys.stderr)
        return False


def apply(config, original, updated, metadata):
    tool = shutil.which("limine-mkinitcpio")
    if tool is None:
        raise ValueError("limine-mkinitcpio is unavailable")
    if subprocess.run(["findmnt", "--mountpoint", "/boot"],
                      stdout=subprocess.DEVNULL).returncode != 0:
        raise ValueError("/boot must be mounted")

    with tempfile.TemporaryDirectory(prefix=".vconsole-numpad-", dir=config.parent) as directory:
        stage = Path(directory) / "vconsole.conf"
        stage.write_bytes(updated)
        os.chown(stage, metadata.st_uid, metadata.st_gid)
        shutil.copystat(config, stage)
        with tempfile.NamedTemporaryFile(prefix=f"{config.name}.before-numpad-",
                                         dir=config.parent, delete=False) as backup:
            backup.write(original)
        print(f"[backup] {backup.name}", flush=True)

        if not os.path.samestat(config.lstat(), metadata) or config.read_bytes() != original:
            raise ValueError(f"{config} changed during setup")
        os.replace(stage, config)
        if not rebuild(tool):
            print("[failed] Rebuild failed. Restoring keyboard configuration.", file=sys.stderr)
            shutil.copyfile(backup.name, stage)
            os.chown(stage, metadata.st_uid, metadata.st_gid)
            shutil.copystat(config, stage)
            os.replace(stage, config)
            if rebuild(tool):
                print("[recovered] Original configuration and boot image restored.", file=sys.stderr)
            else:
                print("[failed] Recovery rebuild failed. Resolve this before rebooting.", file=sys.stderr)
            return 1
    print("[done] Plymouth keypad change takes effect on the next boot.")
    return 0


def configure(config, mode):
    metadata = config.lstat()
    if not stat.S_ISREG(metadata.st_mode):
        raise ValueError(f"{config} must be a regular file")
    original = config.read_bytes()
    updated = updated_config(original)
    if updated is None:
        return 0
    if mode == "inspect":
        return 3
    return apply(config, original, updated, metadata)


mode, filename = sys.argv[1:]
config = Path(filename)
try:
    if mode == "inspect":
        sys.exit(configure(config, mode))
    directory = os.open(config.parent, os.O_RDONLY | os.O_DIRECTORY)
    try:
        fcntl.flock(directory, fcntl.LOCK_EX)
        sys.exit(configure(config, mode))
    finally:
        os.close(directory)
except (OSError, ValueError) as error:
    print(f"[failed] Plymouth keypad: {error}", file=sys.stderr)
    sys.exit(1)
PYTHON
}

offer_plymouth_keypad() {
  local config=$1 status=0
  plymouth_keypad_config inspect "$config" || status=$?
  case "$status" in
    0) return 0 ;;
    3) ;;
    *) return 1 ;;
  esac

  if (( dry_run )); then
    printf '[plan] Ask whether to add numpad:mac to %s and rebuild the Limine boot image (default No).\n' "$config"
  elif ask_yes "Make the keypad enter digits at Plymouth disk unlock? This changes $config and rebuilds the boot image."; then
    plymouth_keypad_config apply "$config"
  else
    printf '[skip] Plymouth keypad change was declined.\n'
  fi
}

configure_bash_history() {
  local rc="$HOME/.bashrc"
  # Expand history options only when Bash reads the startup file.
  # shellcheck disable=SC2016
  local rule='case ":${HISTCONTROL-}:" in *:ignorespace:*|*:ignoreboth:*) ;; *) HISTCONTROL="${HISTCONTROL:+$HISTCONTROL:}ignorespace" ;; esac'
  if [[ -f "$rc" ]] && grep -Fxq -- "$rule" "$rc"; then
    return 0
  fi
  if (( dry_run )); then
    printf '[plan] Exclude leading-space commands from Bash history in %s.\n' "$rc"
    return 0
  fi
  printf '\n# Skip leading-space commands without replacing other history options.\n%s\n' "$rule" >> "$rc" || return 1
}

starting_window_apps() {
  # Workspace, label, case-insensitive class matcher, executable and arguments.
  # Specific web apps must precede their browsers.
  cat <<'APPS'
2	ChatGPT	^(org[.]omarchy[.]chatgpt|((chrome|chromium|brave|helium)[-_])?chatgpt[.]com([_-].*)?)$	omarchy-launch-webapp|https://chatgpt.com|--class=org.omarchy.chatgpt
1	Helium	^(helium(-browser)?|net[.]imput[.]helium)$	helium-browser
3	T3 Code	^(t3[ -]?code|com[.]t3tools[.]t3code)$	t3code
4	Kitty	^kitty$	kitty
9	Brave	^(brave(-browser)?(-stable)?|com[.]brave[.]browser)$	brave
10	KeePassXC	^(keepassxc|org[.]keepassxc[.]keepassxc)$	keepassxc
APPS
}

starting_window_command() {
  case "${launch[0]}" in
    omarchy-launch-webapp)
      local browser
      browser=$(omarchy-cmd-default-browser 2>/dev/null)
      case "$browser" in
        chromium*|google-chrome*|brave*|microsoft-edge*|opera*|vivaldi*|helium*) ;;
        *)
          command -v google-chrome-stable >/dev/null ||
            command -v google-chrome >/dev/null || command -v chromium >/dev/null || return 1
          ;;
      esac
      ;;
    t3code)
      if ! command -v t3code >/dev/null; then
        local appimage="$HOME/.local/share/t3code/T3-Code.AppImage"
        [[ -x "$appimage" ]] || return 1
        launch=("$appimage")
      fi
      ;;
    helium-browser|brave|keepassxc)
      if ! command -v "${launch[0]}" >/dev/null; then
        local flatpak_id
        case "${launch[0]}" in
          helium-browser) flatpak_id=net.imput.helium ;;
          brave) flatpak_id=com.brave.Browser ;;
          keepassxc) flatpak_id=org.keepassxc.KeePassXC ;;
        esac
        flatpak info "$flatpak_id" >/dev/null 2>&1 || return 1
        launch=(flatpak run "$flatpak_id")
      fi
      ;;
  esac
  command -v "${launch[0]}" >/dev/null
}

starting_window_notice() {
  printf '%s\n' "$1" >&2
  notify-send 'Starting windows' "$1" 2>/dev/null || true
}

starting_window_clients() {
  hyprctl -j clients | jq -r '
    if type != "array" then error("expected Hyprland clients") else .[] end
    | select(.mapped != false and (.address | test("^0x[0-9a-fA-F]+$")))
    | select(.workspace.name != "special:qconsole")
    | [.address, .workspace.id, (.class // ""), (.initialClass // "")]
    | join("|")'
}

starting_window_destination() {
  local id
  # A previous launcher may have opened Codex with Kitty as its terminal.
  [[ "${1,,}" == org.omarchy.codex || "${2,,}" == org.omarchy.codex ]] && return 0
  for id in "${app_order[@]}"; do
    if [[ "${1,,}" =~ ${matchers[$id]} || "${2,,}" =~ ${matchers[$id]} ]]; then
      printf '%s\n' "$id"
      return
    fi
  done
}

starting_window_move() {
  local id=$1 address=$2 result
  result=$(hyprctl eval "hl.dispatch(hl.dsp.window.move({ workspace = \"$id\", follow = false, window = \"address:$address\" }))") &&
    [[ "$result" == ok || -z "$result" ]] ||
    starting_window_notice "Could not move a window to workspace $id."
}

run_starting_windows() {
  set -o pipefail
  local lock_dir="${XDG_RUNTIME_DIR:-${XDG_STATE_HOME:-$HOME/.local/state}}"
  local lock clients address workspace class initial destination target id label matcher command_line pid
  local -a app_order=() launch=() other_addresses=() other_workspaces=()
  local -A matchers=() labels=() commands=() occupied=() present=() starting_pids=()
  mkdir -p -- "$lock_dir" || return 1
  exec {lock}>"$lock_dir/omarchy-starting-windows.lock" || return 1
  flock -n "$lock" || return 0

  while IFS=$'\t' read -r id label matcher command_line; do
    app_order+=("$id")
    labels[$id]=$label
    matchers[$id]=$matcher
    commands[$id]=$command_line
  done < <(starting_window_apps)

  if ! clients=$(starting_window_clients); then
    starting_window_notice 'Could not read Hyprland windows.'
    return 1
  fi
  while IFS='|' read -r address workspace class initial; do
    [[ -n "$address" ]] || continue
    destination=$(starting_window_destination "$class" "$initial")
    if [[ -n "$destination" ]]; then
      present[$destination]=1
      [[ "$workspace" == "$destination" ]] || starting_window_move "$destination" "$address"
    else
      other_addresses+=("$address")
      other_workspaces+=("$workspace")
      occupied[$workspace]=1
    fi
  done <<< "$clients"

  if (( ${#other_addresses[@]} )); then
    workspace=${other_workspaces[0]}
    if [[ ! "$workspace" =~ ^[1-9][0-9]*$ || -n "${matchers[$workspace]:-}" || ${#occupied[@]} != 1 ]]; then
      target=1
      while [[ -n "${matchers[$target]:-}${occupied[$target]:-}" ]]; do
        ((target += 1))
      done
      for address in "${other_addresses[@]}"; do
        starting_window_move "$target" "$address"
      done
    fi
  fi

  # Keep the web app first for class matching, but start its browser first.
  local -A attempts=()
  local browser_id='' web_id='' quiet=0 deadline=$((SECONDS + 20))
  local log="$lock_dir/omarchy-starting-windows.log"
  (umask 077; : > "$log") || log=/dev/null
  for id in "${app_order[@]}"; do
    [[ -z "${present[$id]:-}" ]] || continue
    case ${commands[$id]} in
      omarchy-launch-webapp\|*) web_id=$id; continue ;;
      helium-browser) browser_id=$id ;;
    esac
    IFS='|' read -ra launch <<< "${commands[$id]}"
    starting_window_command || continue
    "${launch[@]}" {lock}>&- </dev/null >/dev/null 2>>"$log" &
    starting_pids[$id]=$!
  done

  # Wait for a mapped browser window, even if its launcher already exited.
  # Allow the web app its own timeout if the browser fails to appear.
  while (( quiet < 6 )); do
    if [[ -n "$web_id" && ( -z "${starting_pids[${browser_id:-none}]+x}" || $SECONDS -ge $deadline ) ]]; then
      if [[ -n "$browser_id" && -n "${starting_pids[$browser_id]+x}" ]]; then
        starting_window_notice "No window appeared for ${labels[$browser_id]}."
        unset 'starting_pids[$browser_id]'
      fi
      IFS='|' read -ra launch <<< "${commands[$web_id]}"
      if [[ -z "${present[$web_id]:-}" ]] && starting_window_command; then
        "${launch[@]}" {lock}>&- </dev/null >/dev/null 2>>"$log" &
        starting_pids[$web_id]=$!
        deadline=$((SECONDS + 20))
      fi
      web_id=''
    fi
    (( SECONDS < deadline )) || break
    if clients=$(starting_window_clients); then
      ((quiet += 1))
      while IFS='|' read -r address workspace class initial; do
        [[ -n "$address" ]] || continue
        destination=$(starting_window_destination "$class" "$initial")
        [[ -n "$destination" ]] || continue
        if [[ "$workspace" != "$destination" ]]; then
          if (( ${attempts[$address]:-0} < 3 )); then
            starting_window_move "$destination" "$address"
            attempts[$address]=$(( ${attempts[$address]:-0} + 1 ))
          elif (( attempts[$address] == 3 )); then
            starting_window_notice "Could not verify ${labels[$destination]} on workspace $destination."
            attempts[$address]=4
          fi
          if (( attempts[$address] <= 3 )); then quiet=0; fi
        fi
        present[$destination]=1
      done <<< "$clients"
    else
      quiet=0
    fi
    for id in "${!starting_pids[@]}"; do
      pid=${starting_pids[$id]}
      if [[ -n "$pid" ]] && ! kill -0 "$pid" 2>/dev/null; then
        if ! wait "$pid"; then
          starting_window_notice "Could not launch ${labels[$id]}."
          unset 'starting_pids[$id]'
          continue
        fi
        starting_pids[$id]=
      fi
      if [[ -n "${present[$id]:-}" ]]; then
        unset 'starting_pids[$id]'
      fi
    done
    if (( ${#starting_pids[@]} )) || [[ -n "$web_id" ]]; then quiet=0; fi
    (( quiet >= 6 )) || sleep 0.25
  done
  for id in "${!starting_pids[@]}"; do
    starting_window_notice "No window appeared for ${labels[$id]}."
  done
}

offer_starting_windows() {
  local listing
  listing=$(starting_window_apps | sort -t $'\t' -k1,1n |
    awk -F '\t' '{printf "%s%s %s", (NR == 1 ? "" : " · "), $1, $2}')
  if (( dry_run )); then
    printf '[plan] Offer to replace SUPER+W with starting windows (default No).\n%s\n' "$listing"
    return 0
  fi
  local prompt
  printf -v prompt 'Replace SUPER+W with starting windows?\n%s\n' "$listing"
  ask_yes "$prompt" || return 0

  local bindings="${XDG_CONFIG_HOME:-$HOME/.config}/hypr/bindings.lua"
  local launcher="$HOME/.local/bin/omarchy-starting-windows"
  {
    printf '#!/usr/bin/env bash\n'
    declare -f starting_window_apps starting_window_command starting_window_notice \
      starting_window_clients starting_window_destination starting_window_move run_starting_windows
    printf '\nrun_starting_windows "$@"\n'
  } | install_starting_windows "$bindings" "$launcher"
}

install_starting_windows() {
  # shellcheck disable=SC2016
  python3 -c '
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile

binding, launcher = (Path(arg).resolve() for arg in sys.argv[1:])
script = sys.stdin.buffer.read()
start = b"-- BEGIN managed starting windows"
end = b"-- END managed starting windows"
block = start + b"\n" + (
    b"o.rebind(\"SUPER + W\", \"Starting windows\", "
    b"[=[\"$HOME/.local/bin/omarchy-starting-windows\"]=])\n"
) + end + b"\n"

def replace(path, data, mode):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as handle:
        temp = Path(handle.name)
        try:
            handle.write(data)
            handle.close()
            temp.chmod(mode)
            temp.replace(path)
        finally:
            temp.unlink(missing_ok=True)

def validate():
    if os.environ.get("HYPRLAND_INSTANCE_SIGNATURE"):
        subprocess.run(["hyprctl", "reload", "config-only"], check=True)
        errors = subprocess.check_output(["hyprctl", "configerrors"], text=True).strip()
        if errors:
            raise ValueError(errors)
    else:
        subprocess.run(["Hyprland", "--verify-config"], check=True)

changed = []
try:
    original = binding.read_bytes() if binding.exists() else b""
    if original.count(start) != original.count(end) or original.count(start) > 1:
        raise ValueError("invalid managed starting windows block")
    if start in original:
        pattern = re.escape(start) + rb"\n.*?" + re.escape(end) + rb"(?:\n|$)"
        updated, count = re.subn(pattern, lambda _: block, original, flags=re.S)
        if count != 1:
            raise ValueError("invalid managed starting windows block")
    else:
        updated = original + (b"\n" if original else b"") + block

    subprocess.run(["bash", "-n"], input=script, check=True)
    for path, data, mode in ((launcher, script, 0o755), (binding, updated, 0o644)):
        old = (path.read_bytes(), path.stat().st_mode & 0o777) if path.exists() else None
        new_mode = old[1] if path == binding and old else mode
        if old != (data, new_mode):
            replace(path, data, new_mode)
            changed.append((path, old))
    if any(path == binding for path, _ in changed):
        validate()
except (OSError, ValueError, subprocess.SubprocessError) as error:
    print(f"[failed] Could not configure starting windows: {error}", file=sys.stderr)
    for path, old in reversed(changed):
        if old is None:
            path.unlink()
        else:
            replace(path, *old)
    if os.environ.get("HYPRLAND_INSTANCE_SIGNATURE") and any(path == binding for path, _ in changed):
        subprocess.run(["hyprctl", "reload", "config-only"], check=False)
    sys.exit(1)
print("[done] Super+W launches starting windows.")
' "$@"
}


main() {
  local dry_run=0 failed=0
  while (( $# )); do
    case "$1" in
      -h|--help) usage; return 0 ;;
      --dry-run) dry_run=1 ;;
      *) printf 'Unknown argument: %s\n' "$1" >&2; return 2 ;;
    esac
    shift
  done

  require_omarchy || return 1
  ensure_app KeePassXC org.keepassxc.KeePassXC '' keepassxc keepassxc-git || failed=1
  ensure_app Firefox org.mozilla.firefox firefox firefox firefox-bin firefox-esr firefox-esr-bin || failed=1
  ensure_app LibreWolf io.gitlab.librewolf-community '' librewolf librewolf-bin || failed=1
  ensure_app Helium net.imput.helium '' helium-browser-bin helium-browser || failed=1
  ensure_app Brave com.brave.Browser brave brave-bin brave || failed=1
  ensure_app Zen app.zen_browser.zen zen zen-browser-bin zen-browser || failed=1
  offer_helium_default || failed=1
  keep_browser_theme_policies_off \
    /etc/chromium/policies/managed/color.json \
    /etc/brave/policies/managed/color.json \
    /etc/opt/chrome/policies/managed/color.json \
    /etc/opt/edge/policies/managed/color.json || failed=1
  ensure_desktop_package Restic restic 'Install Restic?' || failed=1
  ensure_desktop_package OpenRGB openrgb 'Install OpenRGB to control lighting on supported RGB devices?' || failed=1
  ensure_desktop_package Dolphin dolphin 'Install Dolphin file manager?' || failed=1
  ensure_desktop_package 'Double Commander' doublecmd-qt6 'Install Double Commander (Qt 6) file manager?' doublecmd || failed=1
  offer_default_file_manager || failed=1
  configure_micro_editor && configure_micro_markdown || failed=1
  ensure_desktop_package GIMP gimp || failed=1
  ensure_desktop_package Krita krita || failed=1
  ensure_desktop_package Kdenlive kdenlive 'Install Kdenlive video editor?' || failed=1
  ensure_desktop_package Geany geany || failed=1
  ensure_desktop_package qBittorrent qbittorrent 'Install qBittorrent?' || failed=1
  ensure_desktop_package 'Signal Desktop' signal-desktop 'Install Signal Desktop?' || failed=1
  offer_blender || failed=1
  ensure_desktop_package smartmontools smartmontools '' smartctl || failed=1
  ensure_desktop_package 'Midnight Commander' mc || failed=1
  if ensure_desktop_package Gwenview gwenview 'Install Gwenview image viewer?'; then
    offer_gwenview_default || failed=1
  else
    failed=1
  fi
  configure_bash_history || failed=1
  configure_keyboard_options || failed=1
  offer_starting_windows || failed=1
  configure_idle_timers || failed=1
  if [[ -f "$HOME/.local/state/omarchy/indicators/stay-awake" ]]; then
    printf '[action] Stay Awake is active. Run omarchy toggle idle allow-idle to use the idle lock.\n'
  fi

  printf '\nKeePassXC: enable browser integration, then pair the extension in each profile.\n'
  offer_plymouth_keypad /etc/vconsole.conf || failed=1
  return "$failed"
}

if [[ "${BASH_SOURCE[0]}" == "$0" ]]; then
  main "$@"
fi
