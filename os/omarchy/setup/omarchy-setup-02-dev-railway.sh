#!/usr/bin/env bash
# Install the Railway cloud CLI and its Codex skill for the current Omarchy user.

usage() {
  cat <<HELP
Usage: $0 [--dry-run | --next-steps]

Run as your normal Omarchy user. Install the Railway CLI and the use-railway
skill for Codex if missing. The official installer needs curl, tar and network access,
defaults to ~/.railway/bin and may update your shell startup file for PATH.
Print instructions for login, verification, project linking and SSH key registration.
Existing installations are checked without requesting upgrades.

  --dry-run     Preview setup without downloads, changes or running Railway.
  --next-steps  Print the follow-up instructions only, without checks or installation.
  -h, --help    Show this help.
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

install_cli() (
  local bin_dir=$1 tmp installer tool
  for tool in curl tar mktemp; do
    if ! command -v "$tool" >/dev/null 2>&1; then
      printf '[failed] Install %s and rerun setup.\n' "$tool" >&2
      return 1
    fi
  done

  tmp=$(mktemp -d) || return 1
  trap 'rm -rf -- "$tmp"' EXIT
  trap 'exit 1' HUP INT TERM
  installer=$tmp/install.sh
  if ! curl -fsSL --proto '=https' -o "$installer" https://railway.com/install.sh ||
     [[ ! -s "$installer" ]] || ! bash -n -- "$installer"; then
    printf '[failed] Could not download a valid Railway installer.\n' >&2
    return 1
  fi

  # The upstream installer probes write access by creating and deleting test.txt
  # and can request sudo if the probe fails.
  if ! mkdir -p -- "$bin_dir" || [[ ! -w "$bin_dir" || ! -x "$bin_dir" ]]; then
    printf '[failed] Railway needs a user-writable directory at %s.\n' "$bin_dir" >&2
    return 1
  fi
  if [[ -e "$bin_dir/test.txt" || -L "$bin_dir/test.txt" ]]; then
    printf '[failed] Move %s/test.txt before running the Railway installer.\n' "$bin_dir" >&2
    return 1
  fi
  if ! TMPDIR="$tmp" bash -- "$installer" --yes --bin-dir "$bin_dir"; then
    printf '[failed] The official Railway installer failed.\n' >&2
    return 1
  fi
)

verify_cli() {
  local cli=$1 version help
  if [[ ! -f "$cli" || ! -x "$cli" ]] || ! version=$("$cli" --version) ||
     [[ ! "$version" =~ ^railway[[:space:]]+[0-9]+\.[0-9]+\.[0-9]+ ]]; then
    printf '[failed] Cannot verify the Railway cloud CLI at %s. Check PATH and resolve any name conflict.\n' "$cli" >&2
    return 1
  fi
  if ! help=$("$cli" skills install --help) || [[ "$help" != *--agent* ]]; then
    printf '[failed] %s lacks Railway skills support. Update the Railway cloud CLI and rerun setup.\n' "$cli" >&2
    return 1
  fi
  printf '[ready] %s (%s)\n' "$version" "$cli"
}

skill_present() {
  [[ -f "$1" && -r "$1" && -s "$1" ]]
}

next_steps() {
  cat <<'STEPS'
Next steps

1. Open a new terminal and check that Railway is on PATH.

   railway --version

2. Restart Codex and check that use-railway appears in the skills list.

3. Sign in if needed. Authorize the CLI in your browser and return here.

   railway login

   On a machine without a browser, use this instead.

   railway login --browserless

4. Check your account and accessible projects.

   railway whoami
   railway list

5. Optional — link an existing project from its project directory.

   railway link

   Select the workspace, project and environment. Look for this prompt.

   ? Select a service (optional) <esc to skip>

   Press ESC to skip (preferred). This links the project without selecting a service.

   Verify the linked project and environment.

   railway status

6. Optional — register an SSH public key with Railway.

   Replace Identifier-Name-For-Project-And-OS with a name you recognize.

   railway ssh keys add --key "$HOME/.ssh/id_ed25519.pub" --name "Identifier-Name-For-Project-And-OS"

   If Railway reports "Key not found", retry without --key and its path.
   Choose the intended local key if prompted.

   railway ssh keys add --name "Identifier-Name-For-Project-And-OS"

   After registration, verify that the key appears under the name you chose.

   railway ssh keys list

Documentation: https://docs.railway.com/cli
STEPS
}

main() {
  local dry_run=0 steps_only=0 cli bin_dir skill
  while (( $# )); do
    case "$1" in
      -h|--help) usage; return 0 ;;
      --dry-run) dry_run=1 ;;
      --next-steps) steps_only=1 ;;
      *) printf 'Unknown argument: %s\n' "$1" >&2; return 2 ;;
    esac
    shift
  done

  if (( steps_only )); then
    next_steps
    return
  fi

  require_omarchy || return 1
  bin_dir=${RAILWAY_BIN_DIR:-${RAILWAY_HOME:-"$HOME/.railway"}/bin}
  skill=$HOME/.codex/skills/use-railway/SKILL.md
  cli=$(type -P railway) || cli=$bin_dir/railway

  if [[ -e "$cli" || -L "$cli" ]]; then
    printf '[found] %s\n' "$cli"
  elif (( dry_run )); then
    printf '[plan] Install the Railway CLI in %s using the official installer.\n' "$bin_dir"
  else
    install_cli "$bin_dir" || return 1
  fi

  if (( dry_run )); then
    printf '[plan] Verify the Railway CLI version and skills support.\n'
    if skill_present "$skill"; then
      printf '[found] %s\n' "$skill"
    else
      printf '[plan] Run railway skills install --agent codex and verify %s.\n' "$skill"
    fi
    return 0
  fi

  local -x RAILWAY_NO_AUTO_UPDATE=1
  verify_cli "$cli" || return 1
  if ! type -P railway >/dev/null; then
    printf '[action] If railway is unavailable in a new terminal, add %s to PATH.\n' "$bin_dir"
  fi
  if ! skill_present "$skill"; then
    if ! "$cli" skills install --agent codex || ! skill_present "$skill"; then
      printf '[failed] Could not install or verify %s. Check the skill directory and rerun setup.\n' "$skill" >&2
      return 1
    fi
  fi
  printf '[ready] Railway skill for Codex (%s)\n' "$skill"
  printf '\nRailway setup completed\n\n'
  next_steps
}

if [[ "${BASH_SOURCE[0]}" == "$0" ]]; then
  main "$@"
fi
