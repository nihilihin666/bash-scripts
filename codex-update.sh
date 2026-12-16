#!/usr/bin/env bash

set -euo pipefail

# Update Codex through its active Omarchy mise installation or user npm.

readonly PACKAGE="@openai/codex"

usage() {
    cat <<EOF
Update the Codex CLI as the current user. Uses mise for Omarchy-managed
Codex and npm for npm installations.

Usage: $0 [--help]

Options:
  -h, --help  Show this help.

Run as your normal user, without sudo. For npm, a stale active CLI is
reported as an error even if the package in the chosen prefix is current.
EOF
}

die() {
    echo "Error: $*" >&2
    exit 1
}

parse_args() {
    case "$#" in
        0) ;;
        1)
            case "$1" in
                -h|--help) usage; exit 0 ;;
                *) die "unknown argument: $1" ;;
            esac
            ;;
        *) die "this script does not accept positional arguments" ;;
    esac
}

require_normal_user() {
    [[ ${EUID:-$(id -u)} -ne 0 ]] \
        || die "run this updater as your normal user, not as root or through sudo."
}

require_npm() {
    command -v npm >/dev/null 2>&1 \
        || die "npm is required to install or update ${PACKAGE}."
}

print_section() {
    echo "========================================"
    echo "$1"
    echo "========================================"
}

get_installed_version() {
    local prefix="${1:-}"
    local args=(-g)

    if [[ -n "$prefix" ]]; then
        args+=(--prefix "$prefix")
    fi
    args+=("$PACKAGE" --depth=0)

    npm list "${args[@]}" 2>/dev/null \
        | sed -n 's/.*@openai\/codex@\([^[:space:]]*\).*/\1/p' \
        | head -n 1 || true
}

print_current_versions() {
    local npm_version

    print_section "Current Codex versions"
    if command -v codex >/dev/null 2>&1; then
        echo "codex CLI: $(codex --version || true)"
    else
        echo "codex CLI: not installed"
    fi

    npm_version="$(get_installed_version)"
    if [[ -n "$npm_version" ]]; then
        echo "npm package: ${PACKAGE}@${npm_version}"
    else
        echo "npm package: not installed"
    fi
}

prefix_is_writable() {
    local path="$1"

    while [[ ! -e "$path" && "$path" != "/" ]]; do
        path="$(dirname -- "$path")"
    done
    [[ -w "$path" ]]
}

resolve_install_prefix() {
    local active_prefix

    active_prefix="$(npm config get prefix)"
    if prefix_is_writable "$active_prefix"; then
        printf '%s\n' "$active_prefix"
    else
        printf '%s\n' "$HOME/.local"
    fi
}

install_update() {
    local install_prefix="$1"

    print_section "Updating Codex"
    echo "Installing into user-owned npm prefix: $install_prefix"
    mkdir -p "$install_prefix"
    npm install -g --prefix "$install_prefix" "${PACKAGE}@latest"
}

check_active_cli() {
    local prefix=$1 expected=$2 active version
    if ! active="$(command -v codex)"; then
        die "codex is not on PATH. Add $prefix/bin to PATH and check codex --version."
    fi
    version="$(codex --version)" || die "cannot check the active Codex CLI at $active."
    if [[ "${version##* }" != "$expected" ]]; then
        die "active Codex at $active reports '$version', expected $expected. Check PATH and put $prefix/bin first."
    fi
}

verify_update() {
    local install_prefix="$1"
    local expected_version="$2"
    local updated_version

    print_section "Updated versions"
    npm list -g --prefix "$install_prefix" "$PACKAGE" --depth=0 || true
    updated_version="$(get_installed_version "$install_prefix")"
    [[ "$updated_version" == "$expected_version" ]] \
        || die "npm reports ${updated_version:-no installed version}, expected $expected_version."

    check_active_cli "$install_prefix" "$expected_version"
    echo "Active codex binary: $(command -v codex)"
}

codex_provider() {
    local active=$1 resolved data_dir
    data_dir="${MISE_DATA_DIR:-${XDG_DATA_HOME:-$HOME/.local/share}/mise}"
    resolved=$(realpath -m -- "$active") || return 1
    case "$active:$resolved" in
        "$data_dir"/command-wrappers/bin/codex:*|"$data_dir"/shims/codex:*|\
        *:"$data_dir"/installs/codex/*|*:"$HOME"/.local/share/mise/installs/codex/*)
            printf 'mise\n'
            ;;
        *:*/node_modules/@openai/codex/*)
            printf 'npm\n'
            ;;
        *)
            if [[ "$active" == /* ]] && grep -Eq '^ID=("omarchy"|omarchy)$' /etc/os-release 2>/dev/null; then
                return 1
            fi
            printf 'npm\n'
            ;;
    esac
}

update_mise_codex() (
    local active=$1
    command -v mise >/dev/null 2>&1 || die "mise is required to update $active."
    # Resolve workstation tool configuration outside the caller's project.
    cd / || exit 1
    if mise which codex >/dev/null 2>&1; then
        mise upgrade codex || exit "$?"
    else
        mise install codex || exit "$?"
    fi
    "$active" --version
)

main() {
    local latest_version install_prefix installed_version
    local active provider
    local path_already_included=0

    parse_args "$@"
    require_normal_user
    if active=$(command -v codex); then
        provider=$(codex_provider "$active") ||
            die "cannot identify the provider for $active; update it through its installer."
        if [[ "$provider" == mise ]]; then
            update_mise_codex "$active"
            return
        fi
    fi
    require_npm
    print_current_versions

    echo
    print_section "Checking latest available version"
    latest_version="$(npm view "$PACKAGE" version)"
    echo "Latest available: $latest_version"
    echo

    install_prefix="$(resolve_install_prefix)"
    installed_version="$(get_installed_version "$install_prefix")"
    if [[ "$installed_version" == "$latest_version" ]]; then
        check_active_cli "$install_prefix" "$latest_version"
        echo "Codex is already up to date."
        return 0
    fi

    case ":${PATH}:" in
        *":${install_prefix}/bin:"*) path_already_included=1 ;;
    esac

    install_update "$install_prefix"
    hash -r
    # A new installation may need PATH setup. Never mask a stale active CLI.
    if ! command -v codex >/dev/null 2>&1; then
        export PATH="$install_prefix/bin:$PATH"
    fi
    echo
    verify_update "$install_prefix" "$latest_version"

    if [[ "$path_already_included" -ne 1 ]]; then
        echo "Add ${install_prefix}/bin to your shell PATH to use this installation in new terminals."
    fi

    echo
    echo "Codex update completed."
}

if [[ "${BASH_SOURCE[0]:-$0}" == "$0" ]]; then
    main "$@"
fi
