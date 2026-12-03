#!/usr/bin/env bash
# Run Omarchy's system update, then offer a separate firmware update.

usage() {
  cat <<HELP
Usage: $0 [--dry-run]

Run Omarchy's normal system update without its confirmation or reboot prompt.
After it succeeds, ask whether to run the firmware updater (default No).
Run as your normal Omarchy user. The built-in updaters handle sudo.

  --dry-run   Show the update plan without running either updater.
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

main() {
  local dry_run=0 status=0 answer
  while (( $# )); do
    case "$1" in
      -h|--help) usage; return 0 ;;
      --dry-run) dry_run=1 ;;
      *) printf 'Unknown argument: %s\n' "$1" >&2; return 2 ;;
    esac
    shift
  done

  require_omarchy || return 1
  if (( dry_run )); then
    printf '[plan] Run omarchy update -y, with reboot left to the user.\n'
    printf '[plan] After success, ask whether to run omarchy update firmware (default No).\n'
    return 0
  fi

  # Let the system update finish without rebooting before the firmware prompt.
  OMARCHY_UPDATE_UNATTENDED=1 omarchy update -y || status=$?
  if (( status != 0 )); then
    printf '[failed] Omarchy system update exited with status %s. Skipping firmware.\n' "$status" >&2
    return "$status"
  fi

  printf 'Check for and install firmware updates? [y/N] ' >&2
  if read -r answer && [[ "${answer,,}" == y || "${answer,,}" == yes ]]; then
    omarchy update firmware
  else
    printf '[skip] Firmware update was declined.\n'
  fi
}

if [[ "${BASH_SOURCE[0]}" == "$0" ]]; then
  main "$@"
fi
