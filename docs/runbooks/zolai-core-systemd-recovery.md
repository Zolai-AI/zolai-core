# Zolai Core native systemd recovery

## Scope

`zolai-core-dev.service` runs the API from `/home/ubuntu/zolai-core` on
`127.0.0.1:8001`. Nginx remains the HTTPS terminator for `api.zolai.space`.
This runbook changes only the API service's dedicated systemd drop-in. It does
not change Nginx, DNS, firewall rules, service environment files, or memory
limits.

## Restart policy

The tracked policy at
`deploy/systemd/zolai-core-dev.service.d/restart-policy.conf` retains the base
unit's `on-failure` behavior and adds:

- `RestartForceExitStatus=SIGTERM`, so an unexpected SIGTERM is restarted.
- `RestartSec=60`, so a restart waits one minute.
- `StartLimitIntervalSec=10min` and `StartLimitBurst=3`, limiting automatic
  starts to three within ten minutes.

A deliberate `systemctl stop` remains a stop. Do not use this policy to mask a
persistent failure. Inspect the journal after the start limit is hit.

## Install or update

Run this from the authoritative checkout on the systemd host:

```bash
cd /home/ubuntu/zolai-core
./scripts/install-systemd-restart-policy.sh
```

The installer verifies the base unit exists and, before changing the drop-in,
backs up the current unit and any changed existing `restart-policy.conf` to
`/var/backups/zolai-core-systemd/`. It installs the tracked drop-in atomically,
runs `systemctl daemon-reload`, then restarts the service if it is active or
starts it if it is inactive. It touches no service other than
`zolai-core-dev.service`.

## Validate

```bash
sudo systemctl show zolai-core-dev.service \
  --property=ActiveState,Restart,RestartUSec,RestartForceExitStatus,StartLimitIntervalUSec,StartLimitBurst
curl --fail --silent --show-error http://127.0.0.1:8001/health
curl --fail --silent --show-error https://api.zolai.space/health
```

Expected effective settings are `Restart=on-failure`, `RestartUSec=1min`,
`RestartForceExitStatus=TERM` (systemd display for configured SIGTERM),
`StartLimitIntervalUSec=10min`, and
`StartLimitBurst=3`.

## Rollback

Use the backup path printed by the installer, then reload and restart only the
Zolai API service:

```bash
sudo cp /var/backups/zolai-core-systemd/zolai-core-dev.service.restart-policy.conf.<timestamp>.bak \
  /etc/systemd/system/zolai-core-dev.service.d/restart-policy.conf
sudo systemctl daemon-reload
sudo systemctl restart zolai-core-dev.service
```

If the policy was newly installed and no backup exists, remove only this
tracked drop-in, reload systemd, then restart the same service:

```bash
sudo rm /etc/systemd/system/zolai-core-dev.service.d/restart-policy.conf
sudo systemctl daemon-reload
sudo systemctl restart zolai-core-dev.service
```
