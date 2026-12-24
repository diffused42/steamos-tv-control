"""The only code that runs as root.

The script below is passed to /bin/sh as text through pkexec, so no file that the user could
change is ever run as root. It accepts only device numbers, and checks their form again itself.
It writes two fixed files and a root-owned note of the previous state. It uses no network.
"""

from __future__ import annotations

import re
import subprocess

from .host import run_host

RULE_PATH = "/etc/udev/rules.d/90-steamos-tv-control.rules"
KEEP_PATH = "/etc/atomic-update.conf.d/steamos-tv-control.conf"
STATE_DIR = "/var/lib/steamos-tv-control"

_SCRIPT = r"""set -eu
umask 022
PATH=/usr/sbin:/usr/bin:/sbin:/bin
export PATH
root='@ROOT@'
marker='# Managed by SteamOS TV Control'
rule="$root/etc/udev/rules.d/90-steamos-tv-control.rules"
keep="$root/etc/atomic-update.conf.d/steamos-tv-control.conf"
state="$root/var/lib/steamos-tv-control"

fail() { echo "$1" >&2; exit 3; }

ours() {
    [ ! -e "$1" ] && [ ! -L "$1" ] && return 0
    [ -f "$1" ] && [ ! -L "$1" ] && [ "$(head -n 1 "$1")" = "$marker" ]
}

put() {
    dir=$(dirname "$1")
    [ -d "$dir" ] || mkdir -p "$dir"
    tmp=$(mktemp "$dir/.stc.XXXXXX")
    cat >"$tmp"
    chmod 0644 "$tmp"
    mv -f "$tmp" "$1"
}

reload_rules() {
    [ -n "$root" ] && return 0
    udevadm control --reload
}

action=$1
usb=$2
pci=$3
case $action in install | uninstall) ;; *) fail "Unknown action" ;; esac
ours "$rule" || fail "$rule belongs to something else"
ours "$keep" || fail "$keep belongs to something else"

if [ "$action" = uninstall ]; then
    rm -f "$rule" "$keep"
    reload_rules
    if [ -f "$state/previous" ]; then
        while read -r file value; do
            case $file in
                /sys/bus/usb/devices/*/power/wakeup | /sys/bus/pci/devices/*/power/wakeup) ;;
                *) continue ;;
            esac
            case $file in *..*) continue ;; esac
            case $value in enabled | disabled) ;; *) continue ;; esac
            if [ -w "$root$file" ]; then echo "$value" >"$root$file"; fi
        done <"$state/previous"
    fi
    rm -rf "$state"
    exit 0
fi

vendor=${usb%%:*}
product=${usb##*:}
for part in "$vendor" "$product"; do
    case $part in [0-9a-f][0-9a-f][0-9a-f][0-9a-f]) ;; *) fail "Bad USB number" ;; esac
done
[ "$usb" = "$vendor:$product" ] || fail "Bad USB number"
hex='[0-9a-f]'
case $pci in
    none) ;;
    $hex$hex$hex$hex:$hex$hex:$hex$hex.[0-7]) ;;
    *) fail "Bad PCI address" ;;
esac

mkdir -p "$state"
chmod 0755 "$state"
note() {
    if [ -r "$root$1" ] && ! grep -qs "^$1 " "$state/previous"; then
        echo "$1 $(cat "$root$1")" >>"$state/previous"
    fi
}
turn_on() {
    note "$1"
    if [ -w "$root$1" ]; then echo enabled >"$root$1"; fi
}
for dev in "$root"/sys/bus/usb/devices/*; do
    [ -r "$dev/idVendor" ] || continue
    [ "$(cat "$dev/idVendor"):$(cat "$dev/idProduct")" = "$usb" ] || continue
    turn_on "${dev#"$root"}/power/wakeup"
done
[ "$pci" = none ] || turn_on "/sys/bus/pci/devices/$pci/power/wakeup"

{
    echo "$marker"
    echo "# Lets the controller wake the PC from sleep."
    printf 'ACTION=="add|change", SUBSYSTEM=="usb", ENV{DEVTYPE}=="usb_device", '
    printf 'ATTR{idVendor}=="%s", ATTR{idProduct}=="%s", ' "$vendor" "$product"
    printf 'TEST=="power/wakeup", ATTR{power/wakeup}="enabled"\n'
    if [ "$pci" != none ]; then
        printf 'ACTION=="add|change", SUBSYSTEM=="pci", KERNEL=="%s", ' "$pci"
        printf 'TEST=="power/wakeup", ATTR{power/wakeup}="enabled"\n'
    fi
} | put "$rule"
{
    echo "$marker"
    echo "# Asks SteamOS updates to keep these files."
    echo /etc/udev/rules.d/90-steamos-tv-control.rules
    echo /etc/atomic-update.conf.d/steamos-tv-control.conf
} | put "$keep"
reload_rules
"""


class RootStepError(Exception):
    pass


def script(root: str = "") -> str:
    """The exact text run as root. ``root`` is only for tests in a temporary folder."""
    if not re.fullmatch(r"[A-Za-z0-9_./-]*", root):
        raise ValueError("unsafe test folder name")
    return _SCRIPT.replace("@ROOT@", root)


def _run(args: list[str]) -> subprocess.CompletedProcess[str]:
    return run_host(["pkexec", "/bin/sh", "-c", script(), "steamos-tv-control", *args], 300)


def run(action: str, usb_id: str = "none", pci: str = "none") -> None:
    done = _run([action, usb_id, pci])
    if done.returncode == 0:
        return
    if done.returncode == 126:
        raise RootStepError("You closed the password window, so nothing was changed.")
    if done.returncode == 127:
        raise RootStepError(
            "SteamOS could not ask for your password. Switch to Desktop Mode and try again. "
            "If you have never set a password, open Konsole and run: passwd"
        )
    raise RootStepError(done.stderr.strip() or "The admin step failed.")
