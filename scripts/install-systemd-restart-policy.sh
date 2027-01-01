#!/usr/bin/env bash
# Install the tracked zolai-core-dev restart policy on a native systemd host.
# This script only changes zolai-core-dev.service and its dedicated drop-in.
set -euo pipefail

SERVICE="zolai-core-dev.service"
DROP_IN_NAME="restart-policy.conf"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
SOURCE="$REPO_ROOT/deploy/systemd/${SERVICE}.d/$DROP_IN_NAME"
DEST_DIR="/etc/systemd/system/${SERVICE}.d"
DEST="$DEST_DIR/$DROP_IN_NAME"
BACKUP_DIR="${ZOLAI_SYSTEMD_BACKUP_DIR:-/var/backups/zolai-core-systemd}"

if [[ ! -f "$SOURCE" ]]; then
    echo "Tracked restart policy not found: $SOURCE" >&2
    exit 1
fi

if ! command -v systemctl >/dev/null 2>&1; then
    echo "systemctl is required" >&2
    exit 1
fi

if [[ "${EUID}" -ne 0 ]]; then
    exec sudo -- "$0" "$@"
fi

if ! systemctl cat "$SERVICE" >/dev/null 2>&1; then
    echo "Systemd unit not found: $SERVICE" >&2
    exit 1
fi

install -d -m 0755 "$DEST_DIR" "$BACKUP_DIR"

if ! [[ -f "$DEST" ]] || ! cmp -s "$SOURCE" "$DEST"; then
    timestamp="$(date -u +%Y%m%dT%H%M%SZ)"
    fragment_path="$(systemctl show --property=FragmentPath --value "$SERVICE")"
    if [[ ! -f "$fragment_path" ]]; then
        echo "Service unit file is not readable: $fragment_path" >&2
        exit 1
    fi
    unit_backup="$BACKUP_DIR/${SERVICE}.unit.${timestamp}.bak"
    cp -a -- "$fragment_path" "$unit_backup"
    echo "Backed up current unit: $unit_backup"

    if [[ -f "$DEST" ]]; then
        backup="$BACKUP_DIR/${SERVICE}.${DROP_IN_NAME}.${timestamp}.bak"
        cp -a -- "$DEST" "$backup"
        echo "Backed up existing drop-in: $backup"
    fi

    tmp="$(mktemp "$DEST_DIR/.${DROP_IN_NAME}.XXXXXX")"
    trap 'rm -f -- "$tmp"' EXIT
    install -m 0644 -- "$SOURCE" "$tmp"
    mv -f -- "$tmp" "$DEST"
    trap - EXIT
    echo "Installed restart policy: $DEST"
else
    echo "Restart policy already matches tracked version: $DEST"
fi

systemctl daemon-reload
if systemctl is-active --quiet "$SERVICE"; then
    systemctl restart "$SERVICE"
    echo "Restarted $SERVICE"
else
    systemctl start "$SERVICE"
    echo "Started $SERVICE"
fi
