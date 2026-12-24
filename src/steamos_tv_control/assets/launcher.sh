#!/bin/sh
# Starts the current version of SteamOS TV Control. If a new version cannot start,
# goes back to the last one that worked. Works offline.
set -u
base=$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd) || exit 1

read_version() {
    value=
    [ -r "$base/$1" ] && IFS= read -r value <"$base/$1"
    case $value in
        '' | .* | *[!0-9A-Za-z.]*) value= ;;
    esac
    printf '%s' "$value"
}

app_path() { printf '%s/versions/%s/app.AppImage' "$base" "$1"; }

usable() { [ -n "$1" ] && [ -x "$(app_path "$1")" ]; }

write_version() {
    tmp="$base/.$1.$$"
    printf '%s\n' "$2" >"$tmp" && mv -f -- "$tmp" "$base/$1"
}

current=$(read_version current)
good=$(read_version last_good)

# If the last good version is missing, use the newest other one that is still here.
if ! usable "$good"; then
    good=
    for dir in "$base"/versions/*/; do
        name=$(basename -- "$dir")
        if [ "$name" != "$current" ] && usable "$name"; then good=$name; fi
    done
fi

if [ -z "$current" ] || [ "$current" = "$(read_version last_good)" ]; then
    if usable "$current"; then exec "$(app_path "$current")" "$@"; fi
elif [ "${1:-}" = "--agent" ] && usable "$good"; then
    # The background service never runs a version that has not proved it starts.
    exec "$(app_path "$good")" "$@"
elif usable "$current"; then
    if timeout 90 "$(app_path "$current")" --self-check >/dev/null 2>&1; then
        "$(app_path "$current")" "$@"
        code=$?
        # The app records itself in last_good once its window has opened.
        if [ "$(read_version last_good)" = "$current" ]; then exit "$code"; fi
    fi
fi

if usable "$good"; then
    write_version current "$good"
    write_version last_good "$good"
    exec "$(app_path "$good")" --after-fallback "$current" "$@"
fi
echo "SteamOS TV Control: no working version found. Download the AppImage again." >&2
exit 1
