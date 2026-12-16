#!/usr/bin/env bash
# Add Jujutsu, ShellCheck, and VS Code to the Omarchy development environment.

usage() {
  cat <<HELP
Usage: $0 [--dry-run]

Install missing Jujutsu (jj), ShellCheck, and VS Code, check Jujutsu identity settings,
and report existing Omarchy development tools. Run as your normal Omarchy user.
Offer to enable Docker without sudo through Omarchy's confirmation prompt.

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
  return "$failed"
}

if [[ "${BASH_SOURCE[0]}" == "$0" ]]; then
  main "$@"
fi
