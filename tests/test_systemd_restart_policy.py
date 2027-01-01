"""Regression checks for the native Zolai API restart policy assets."""

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
POLICY = ROOT / "deploy/systemd/zolai-core-dev.service.d/restart-policy.conf"
INSTALLER = ROOT / "scripts/install-systemd-restart-policy.sh"
RUNBOOK = ROOT / "docs/runbooks/zolai-core-systemd-recovery.md"


def test_restart_policy_handles_sigterm_with_bounded_retries() -> None:
    text = POLICY.read_text()

    assert "[Unit]" in text
    assert "StartLimitIntervalSec=10min" in text
    assert "StartLimitBurst=3" in text
    assert "[Service]" in text
    assert "Restart=on-failure" in text
    assert "RestartForceExitStatus=SIGTERM" in text
    assert "RestartSec=60" in text
    assert "MemoryMax" not in text


def test_installer_preserves_existing_dropin_and_reloads_only_zolai_service() -> None:
    text = INSTALLER.read_text()

    assert 'SERVICE="zolai-core-dev.service"' in text
    assert "cmp -s" in text
    assert "cp -a -- \"$fragment_path\" \"$unit_backup\"" in text
    assert "cp -a -- \"$DEST\" \"$backup\"" in text
    assert "systemctl daemon-reload" in text
    assert "systemctl restart \"$SERVICE\"" in text
    assert "systemctl start \"$SERVICE\"" in text
    assert "zolai-core-dev.service" in text
    assert "nginx" not in text.lower()


def test_runbook_documents_validation_and_rollback() -> None:
    text = RUNBOOK.read_text()

    assert "127.0.0.1:8001/health" in text
    assert "https://api.zolai.space/health" in text
    assert "Rollback" in text
    assert "systemctl daemon-reload" in text
