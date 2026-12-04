#!/usr/bin/env bash
set -euo pipefail

interface=
new_hostname=
ports=
readonly default_ports='80,443,1025,3000,3001,3306,4200,4321,5000,5173,5174,5432,6379,8000,8025,8080,8888,9000,9001,27017'

usage() {
    cat <<HELP
Usage: scan-local-ips.sh [--interface IFACE] [--ports [PORT,PORT,...]]
                         [--identify-as NEW-NAME]
  -h, --help  Show this help.

Discover hosts on the selected IPv4 LAN. By default, use the interface
from the default IPv4 route. ARP discovery uses sudo when run as a
normal user. --ports checks common web development TCP ports by default.
Supply a comma-separated list to override them. The scan reports TCP
ports reachable from this machine. --identify-as sets this computer’s
persistent hostname before scanning.

Default TCP ports:
  $default_ports

If nmap is missing, install it with pacman, dnf, or apt-get.
HELP
}

die() {
    printf '%s\n' "$*" >&2
    exit 1
}

while (( $# )); do
    case $1 in
        --interface)
            [[ ${2-} && $2 != -* ]] || die '--interface needs an interface name.'
            interface=$2
            shift
            ;;
        --identify-as)
            [[ ${2-} && $2 != -* ]] || die '--identify-as needs a hostname.'
            new_hostname=$2
            shift
            ;;
        --ports)
            ports=$default_ports
            if [[ ${2-} && $2 != -* ]]; then
                ports=$2
                shift
            fi
            ;;
        -h|--help)
            usage
            exit 0
            ;;
        *) die "Unknown option: $1. See --help." ;;
    esac
    shift
done

if [[ $ports ]]; then
    [[ $ports =~ ^[0-9]{1,5}(,[0-9]{1,5})*$ ]] || die 'Use a comma-separated list of TCP ports.'
    IFS=, read -ra requested_ports <<< "$ports"
    for port in "${requested_ports[@]}"; do
        (( 10#$port >= 1 && 10#$port <= 65535 )) || die "Invalid TCP port: $port"
    done
fi

if [[ ! $interface ]]; then
    routes=$(ip -4 route show default)
    interface=$(awk 'NR == 1 {for (i = 1; i < NF; i++) if ($i == "dev") {print $(i+1); exit}}' <<< "$routes")
fi
[[ $interface ]] || die 'No default IPv4 route. Choose an interface with --interface.'

addresses=$(ip -o -4 addr show dev "$interface" scope global)
cidr=$(awk 'NR == 1 {print $4}' <<< "$addresses")
[[ $cidr ]] || die "No LAN IPv4 address found on $interface."
local_ip=${cidr%/*}
routes=$(ip -4 route show default dev "$interface")
gateway=$(awk 'NR == 1 && $2 == "via" {print $3}' <<< "$routes")

elevate=()
if (( EUID != 0 )); then
    command -v sudo >/dev/null || die 'ARP discovery requires sudo or root.'
    elevate=(sudo)
fi

if ! command -v nmap >/dev/null; then
    printf 'Installing nmap…\n' >&2
    if command -v pacman >/dev/null; then
        "${elevate[@]}" pacman -S --needed nmap
    elif command -v dnf >/dev/null; then
        "${elevate[@]}" dnf install nmap
    elif command -v apt-get >/dev/null; then
        "${elevate[@]}" apt-get update
        "${elevate[@]}" apt-get install nmap
    else
        die 'Install nmap with your distribution package manager and run this script again.'
    fi
    command -v nmap >/dev/null || die 'The package manager finished but nmap is unavailable.'
fi

if [[ $new_hostname ]]; then
    "${elevate[@]}" hostnamectl set-hostname "$new_hostname" ||
        die "Could not set hostname to $new_hostname."
fi
local_name=$(hostname)

scan_dir=$(mktemp -d)
trap 'rm -rf -- "$scan_dir"' EXIT

printf 'This computer: %s (%s on %s)\n\n' "$local_name" "$cidr" "$interface"
printf 'Discovering hosts on %s…\n' "$interface" >&2
LC_ALL=C "${elevate[@]}" nmap -e "$interface" -sn -PR -T4 -oN - "$cidr" > "$scan_dir/arp"
awk '
    /^Nmap scan report for / {
        ip = $NF
        name = ""
        if (ip ~ /^\(/) {
            gsub(/[()]/, "", ip)
            name = $(NF-1)
        }
        printf "Host: %s (%s)\tStatus: Up\n", ip, name
    }
    /^MAC Address: / && ip {print ip, "lladdr", tolower($3) > mac_file}
' mac_file="$scan_dir/arp-macs" "$scan_dir/arp" > "$scan_dir/discovery"

: > "$scan_dir/ports"
if [[ $ports ]]; then
    printf 'Checking TCP ports %s…\n' "$ports" >&2
    nmap -e "$interface" -n -Pn -sT -T4 --open -p "$ports" \
        -oG "$scan_dir/ports" "$cidr" >/dev/null
fi

ip neigh show dev "$interface" > "$scan_dir/neighbors"
if [[ -f $scan_dir/arp-macs ]]; then
    cat "$scan_dir/arp-macs" >> "$scan_dir/neighbors"
fi
if command -v avahi-resolve-address >/dev/null && command -v timeout >/dev/null; then
    # Look up responders in parallel with a short deadline for each lookup.
    awk '/^Host: / && (FILENAME == ARGV[1] || /\/open\/tcp\//) {print $2}' "$scan_dir/discovery" "$scan_dir/ports" |
        sort -u |
        xargs -r -n 1 -P 16 timeout 0.6 avahi-resolve-address > "$scan_dir/names" 2>/dev/null || true
else
    : > "$scan_dir/names"
fi

printf '%-15s  %-30s  %-17s  %-13s  %s\n' IP NAME MAC ROLE 'OPEN TCP'
awk -v self="$local_ip" -v hostname="$local_name" -v gateway="$gateway" '
    FILENAME == ARGV[1] {
        for (i = 2; i < NF; i++) if ($i == "lladdr") mac[$1] = $(i+1)
        next
    }
    FILENAME == ARGV[2] {
        name[$1] = $2
        next
    }
    /^Host: / {
        ip = $2
        if ((FILENAME == ARGV[3] && /Status: Up/) || /\/open\/tcp\//) seen[ip] = 1
        if ($3 != "()" && !(ip in name)) {
            name[ip] = $3
            sub(/^\(/, "", name[ip])
            sub(/\)$/, "", name[ip])
        }
        if (/\/open\/tcp\//) {
            entries = $0
            sub(/^.*Ports: /, "", entries)
            count = split(entries, entry, /, /)
            for (i = 1; i <= count; i++) {
                split(entry[i], field, "/")
                if (field[2] == "open" && field[3] == "tcp")
                    open[ip] = open[ip] (open[ip] ? ", " : "") field[1]
            }
        }
    }
    END {
        name[self] = hostname
        print_row(self, "this computer")
        delete seen[self]
        for (ip in seen) print_row(ip, ip == gateway ? "gateway" : "-")
    }
    function print_row(ip, role) {
        printf "%-15s  %-30s  %-17s  %-13s  %s\n", ip, name[ip] ? name[ip] : "-", \
            mac[ip] ? mac[ip] : "-", role, open[ip] ? open[ip] : "-"
    }
' "$scan_dir/neighbors" "$scan_dir/names" "$scan_dir/discovery" "$scan_dir/ports" |
    { IFS= read -r local_row; printf '%s\n' "$local_row"; sort -V; }
