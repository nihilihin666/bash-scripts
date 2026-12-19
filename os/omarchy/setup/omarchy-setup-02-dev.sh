#!/usr/bin/env bash
# Add Jujutsu, ShellCheck, VS Code, and optional game development tools to Omarchy.

usage() {
  cat <<HELP
Usage: $0 [--dry-run]

Install missing Jujutsu (jj), ShellCheck, and VS Code, check Jujutsu identity settings,
and report existing Omarchy development tools. Run as your normal Omarchy user.
Offer to enable Docker without sudo through Omarchy's confirmation prompt.
Offer standard Godot, Vulkan diagnostics, and a group of game development tools
(Blender, FFmpeg, Audacity, MangoHud, RenderDoc, Git LFS, GIMP). Check Godot
and report Vulkan GPU or software rendering warnings without changing drivers.

  --dry-run   Show planned installs without changing the system.
  -h, --help  Show this help.
HELP
}

require_omarchy() {
  if (( EUID == 0 )); then
    printf 'Run this script as your normal Omarchy user.\n' >&2
    return 1
  fi
  if ! grep -Eq '^ID=("omarchy"|omarchy)$' /etc/os-release || ! command -v omarchy >/dev/null 2>&1; then
    printf 'This script requires Omarchy and its CLI.\n' >&2
    return 1
  fi
}

ensure_tool() {
  local tool=$1 package=$2
  if (( dry_run )); then
    if command -v "$tool" >/dev/null 2>&1; then
      printf '[found] %s on PATH.\n' "$tool"
    else
      printf '[plan] Install %s (%s).\n' "$tool" "$package"
    fi
    return 0
  fi
  if ! command -v "$tool" >/dev/null 2>&1; then
    if ! omarchy pkg add "$package"; then
      printf '[failed] Could not install %s.\n' "$package" >&2
      return 1
    fi
  fi
  verify_tool "$tool"
}

verify_tool() {
  local tool=$1
  if ! "$tool" --version >/dev/null; then
    printf '[failed] Could not run %s --version.\n' "$tool" >&2
    return 1
  fi
  printf '[ready] %s\n' "$tool"
}

report_jj_identity() (
  local key value
  # Use a directory outside the caller's repository to check workstation identity.
  cd / || return 1
  # A configuration error is different from an unset name or email.
  if ! jj config list user >/dev/null 2>&1; then
    printf '[failed] Jujutsu could not read its configuration. Run jj config list user to diagnose it.\n' >&2
    return 1
  fi
  for key in user.name user.email; do
    if value=$(jj config get "$key" 2>/dev/null) && [[ "$value" == *[![:space:]]* ]]; then
      printf '[configured] Jujutsu %s\n' "$key"
    else
      printf '[action] Set Jujutsu %s with jj config set --user.\n' "$key"
    fi
  done
)

report_omarchy_tools() {
  local tool
  for tool in git lazygit mise docker; do
    if command -v "$tool" >/dev/null 2>&1; then
      printf '[available] %s\n' "$tool"
    else
      printf '[missing] %s (check the Omarchy installation)\n' "$tool"
    fi
  done
  if (( dry_run )); then
    printf '[plan] Check Docker Compose during setup.\n'
  elif command -v docker >/dev/null 2>&1 && docker compose version >/dev/null 2>&1; then
    printf '[available] Docker Compose\n'
  else
    printf '[missing] Docker Compose (check the Omarchy installation)\n'
  fi
}

offer_sudoless_docker() {
  command -v docker >/dev/null 2>&1 || return 0
  if (( dry_run )); then
    printf '[plan] Offer Docker access without sudo if the account is not in the docker group.\n'
    return 0
  fi

  local user account_groups session_groups
  user=$(id -un) || return 1
  account_groups=$(id -nG "$user") || return 1
  if [[ " $account_groups " == *' docker '* ]]; then
    session_groups=$(id -nG) || return 1
    if [[ " $session_groups " != *' docker '* ]]; then
      printf '[action] Reboot to apply your Docker group membership.\n'
    fi
    return 0
  fi

  USER="$user" OMARCHY_DEFER_REBOOT=1 omarchy setup security sudoless docker
}

ask_yes() {
  local answer
  printf '%s [y/N] ' "$1" >&2
  read -r answer && [[ "${answer,,}" == y || "${answer,,}" == yes ]]
}

check_vulkan() {
  local summary devices
  if ! summary=$(LC_ALL=C vulkaninfo --summary 2>&1); then
    printf '[warning] Vulkan unavailable. vulkaninfo --summary failed.\n%s\n' "$summary" >&2
    return 0
  fi

  # Count hardware separately from CPU implementations that may coexist with it.
  devices=$(awk '
    function record_device() {
      if (cpu) software = 1
      else if (gpu) hardware = 1
      gpu = cpu = 0
    }
    /^[[:space:]]*GPU[0-9]+:/ { record_device() }
    /^[[:space:]]*deviceType[[:space:]]*=/ {
      if (/PHYSICAL_DEVICE_TYPE_(DISCRETE|INTEGRATED)_GPU/) gpu = 1
      if (/PHYSICAL_DEVICE_TYPE_CPU/) cpu = 1
    }
    /deviceName|driverName/ && tolower($0) ~ /llvmpipe|lavapipe|swiftshader|softpipe/ { cpu = 1 }
    END { record_device(); if (hardware) print "gpu"; if (software) print "software" }
  ' <<< "$summary")
  if [[ "$devices" == gpu* ]]; then
    printf '[ready] Vulkan detected a physical GPU.\n'
  else
    printf '[warning] Vulkan did not identify a physical GPU.\n' >&2
  fi
  if [[ "$devices" == *software ]]; then
    printf '[warning] Vulkan lists a software renderer.\n' >&2
  fi
  if [[ "$devices" != gpu* || "$devices" == *software ]]; then
    printf '%s\n' "$summary" >&2
  fi
}

install_game_package() {
  local package=$1 plan
  # Resolve dependencies without changing the system or selecting a GPU driver.
  if ! plan=$(pacman -Sp --needed --print-format '%n %P' -- "$package"); then
    printf '[failed] Could not resolve %s in the configured repositories.\n' "$package" >&2
    return 1
  fi
  if grep -Eq '(^| )(lib32-)?(vulkan|opengl)-driver([= ]|$)|^(xf86-video-|nvidia( |-))' <<< "$plan"; then
    printf '[failed] Skipping %s because its dependencies include a GPU driver.\n%s\n' "$package" "$plan" >&2
    return 1
  fi
  if ! omarchy pkg add "$package" || ! pacman -Qq -- "$package" >/dev/null 2>&1; then
    printf '[failed] Could not install %s.\n' "$package" >&2
    return 1
  fi
}

offer_game_group() {
  local prompt=$1 package tool failed=0
  shift
  if ! pacman -Qq -- "$@" >/dev/null 2>&1; then
    if (( dry_run )); then
      printf '[plan] %s (default No)\n' "$prompt"
    elif ! ask_yes "$prompt"; then
      printf '[skip] Declined %s.\n' "$*"
      return 0
    fi
  fi

  for package in "$@"; do
    # An earlier installation may have pulled this package in as a dependency.
    if pacman -Qq -- "$package" >/dev/null 2>&1; then
      printf '[found] %s installed.\n' "$package"
    elif (( dry_run )); then
      printf '[plan] Install %s if accepted.\n' "$package"
    elif ! install_game_package "$package"; then
      failed=1
      continue
    fi
    (( dry_run )) && continue
    case "$package" in
      godot) verify_tool godot || failed=1 ;;
      vulkan-tools) check_vulkan ;;
      *)
        tool=$package
        [[ "$package" == renderdoc ]] && tool=qrenderdoc
        if command -v "$tool" >/dev/null 2>&1; then
          printf '[ready] %s\n' "$tool"
        else
          printf '[failed] %s is installed but %s is missing from PATH.\n' "$package" "$tool" >&2
          failed=1
        fi
        ;;
    esac
  done
  return "$failed"
}

offer_game_tools() {
  local failed=0
  local -a other=(blender ffmpeg audacity mangohud renderdoc git-lfs gimp)
  if ! pacman -Qq -- godot vulkan-tools "${other[@]}" >/dev/null 2>&1; then
    if (( dry_run )); then
      printf '[plan] Add game dev tools? (default No)\n'
    elif ! ask_yes 'Add game dev tools?'; then
      printf '[skip] Game dev tools were declined.\n'
      return 0
    fi
  fi
  offer_game_group 'Add Godot?' godot || failed=1
  offer_game_group 'Add Vulkan?' vulkan-tools || failed=1
  offer_game_group 'Add other useful game dev tools? (Blender, FFmpeg, Audacity, MangoHud, RenderDoc, Git LFS, GIMP)' "${other[@]}" || failed=1
  return "$failed"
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
  if ensure_tool jj jujutsu; then
    if (( ! dry_run )); then
      report_jj_identity || failed=1
    fi
  else
    failed=1
  fi
  ensure_tool shellcheck shellcheck || failed=1
  ensure_tool code visual-studio-code-bin || failed=1
  report_omarchy_tools
  offer_sudoless_docker || failed=1
  offer_game_tools || failed=1
  return "$failed"
}

if [[ "${BASH_SOURCE[0]}" == "$0" ]]; then
  main "$@"
fi
