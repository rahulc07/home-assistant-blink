#!/bin/sh
# Install or update Blink Security in Home Assistant.
#   wget -qO- https://raw.githubusercontent.com/rahulc07/home-assistant-blink/master/install.sh | sh
# Optional: BLINK_CONFIG=/path/to/config if Home Assistant's folder is not found.
set -eu

SOURCE="${BLINK_SOURCE:-https://github.com/rahulc07/home-assistant-blink/archive/refs/heads/master.tar.gz}"

fail() {
    echo "Error: $*" >&2
    echo "Nothing was changed." >&2
    exit 1
}

# Everything runs from main, on the last line, so that a download of this
# script that is cut short does nothing.
main() {
    config="${BLINK_CONFIG:-}"
    if [ -z "$config" ]; then
        for folder in /config /homeassistant "$HOME/.homeassistant" "$PWD"; do
            if [ -f "$folder/configuration.yaml" ]; then
                config="$folder"
                break
            fi
        done
    fi
    [ -n "$config" ] && [ -d "$config" ] ||
        fail "Home Assistant's config folder was not found. Run this in the Terminal & SSH app."

    parent="$config/custom_components"
    target="$parent/blink_security"
    work="$(mktemp -d)"
    trap 'rm -rf "$work" "$parent/.blink_security.new"' EXIT

    echo "Downloading Blink Security..."
    # Without a time limit, a stalled connection would hang for many minutes.
    wget -T 30 -qO "$work/source.tar.gz" "$SOURCE" || fail "the download failed. Check the internet connection."
    mkdir "$work/source"
    tar xzf "$work/source.tar.gz" -C "$work/source" || fail "the download is damaged. Try again."
    new="$(echo "$work"/source/*/custom_components/blink_security)"
    [ -f "$new/manifest.json" ] || fail "the download is incomplete. Try again."
    version="$(sed -n 's/.*"version": *"\([^"]*\)".*/\1/p' "$new/manifest.json")"

    # Copy first and swap last, so a full disk cannot leave half an install.
    mkdir -p "$parent"
    rm -rf "$parent/.blink_security.new"
    cp -r "$new" "$parent/.blink_security.new" || fail "could not write to $parent."
    rm -rf "$target"
    mv "$parent/.blink_security.new" "$target"
    echo "Installed version $version in $target"

    if command -v ha >/dev/null 2>&1; then
        echo "Restarting Home Assistant. This takes a minute or two..."
        ha core restart || echo "Restart it yourself: Settings > System > power icon."
    else
        echo "Now restart Home Assistant."
    fi
    echo "First time? Go to Settings > Devices & services > Add integration > Blink Security."
}

main "$@"
