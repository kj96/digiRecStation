"""Tests for shell syntax and dry-run execution of lifecycle scripts across OS fixtures."""

from __future__ import annotations

from pathlib import Path
import shutil
import subprocess
import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = [
    REPO_ROOT / "digiRecStation" / "start_recording.sh",
    REPO_ROOT / "digiRecStation" / "start_recording_v2.sh",
    REPO_ROOT / "scripts" / "_common.sh",
    REPO_ROOT / "scripts" / "dev.sh",
    REPO_ROOT / "scripts" / "install.sh",
    REPO_ROOT / "scripts" / "update.sh",
    REPO_ROOT / "scripts" / "uninstall.sh",
    REPO_ROOT / ".agents" / "plugins" / "digirec-toolkit" / "scripts" / "post_edit_check.sh",
]


@pytest.mark.parametrize("script_path", SCRIPTS, ids=lambda p: p.name)
def test_shell_syntax_bash_n(script_path: Path) -> None:
    res = subprocess.run(["bash", "-n", str(script_path)], capture_output=True, text=True, check=False)
    assert res.returncode == 0, f"bash -n failed for {script_path}: {res.stderr}"


def test_udev_helper_validation() -> None:
    helper = REPO_ROOT / "scripts" / "digirec-udev-helper"
    res_bad = subprocess.run(
        ["python3", str(helper), "--stdin"],
        input='{"service_name":"bad;rm -rf /","devices":[]}',
        capture_output=True,
        text=True,
        check=False,
    )
    assert res_bad.returncode == 2
    assert "Invalid service_name" in res_bad.stderr


@pytest.mark.parametrize(
    ("fixture_name", "os_content", "expected_id"),
    [
        ("raspbian", 'PRETTY_NAME="Debian GNU/Linux 13 (trixie)"\nID=debian\nID_LIKE=debian\n', "id=debian"),
        ("ubuntu", 'PRETTY_NAME="Ubuntu 24.04 LTS"\nID=ubuntu\nID_LIKE=debian\n', "id=ubuntu"),
    ],
)
def test_lifecycle_scripts_dry_run(tmp_path: Path, fixture_name: str, os_content: str, expected_id: str) -> None:
    os_file = tmp_path / f"os-release-{fixture_name}"
    os_file.write_text(os_content, encoding="utf-8")

    # dev.sh --dry-run
    res_dev = subprocess.run(
        ["bash", str(REPO_ROOT / "scripts" / "dev.sh"), "--dry-run", "--mock"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert res_dev.returncode == 0, res_dev.stderr
    assert "[DRY-RUN]" in res_dev.stdout

    # install.sh --dry-run
    res_inst = subprocess.run(
        [
            "bash",
            str(REPO_ROOT / "scripts" / "install.sh"),
            "--dry-run",
            "--os-release-file",
            str(os_file),
            "--user",
            "dd",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert res_inst.returncode == 0, res_inst.stderr
    assert expected_id in res_inst.stdout
    assert "/home/ka/.recordings/digiv1.1" in res_inst.stdout

    # update.sh --dry-run
    res_upd = subprocess.run(
        [
            "bash",
            str(REPO_ROOT / "scripts" / "update.sh"),
            "--dry-run",
            "--os-release-file",
            str(os_file),
            "--user",
            "dd",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert res_upd.returncode == 0, res_upd.stderr
    assert "Preserving recordings directory untouched" in res_upd.stdout
    assert "Post-update smoke checks" in res_upd.stdout

    # uninstall.sh --dry-run (must keep recordings by default)
    res_un = subprocess.run(
        [
            "bash",
            str(REPO_ROOT / "scripts" / "uninstall.sh"),
            "--dry-run",
            "--os-release-file",
            str(os_file),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert res_un.returncode == 0, res_un.stderr
    assert "keep_recordings=1" in res_un.stdout
    assert "Preserved user recordings directory" in res_un.stdout


def test_systemd_analyze_verify_units() -> None:
    if not shutil.which("systemd-analyze"):
        pytest.skip("systemd-analyze not available")
    for unit in ("usb-mic-record.service", "digirec-recorder.service", "digirec-dashboard.service"):
        res = subprocess.run(
            ["systemd-analyze", "verify", str(REPO_ROOT / "service" / unit)],
            capture_output=True,
            text=True,
            check=False,
        )
        # Note: templated __INSTALL_DIR__ paths trigger path warnings on hosts where /opt/digiRecStation
        # doesn't exist yet, so check specifically that there are no unit syntax parse errors.
        assert "Failed to parse" not in res.stderr


def test_common_ensure_runtime_permissions_and_port_reader(tmp_path: Path) -> None:
    import getpass
    import stat

    user = getpass.getuser()
    inst = tmp_path / "opt"
    cfg_dir = tmp_path / "etc"
    stor = tmp_path / "rec"
    logs = tmp_path / "logs"
    inst.mkdir()
    cfg_dir.mkdir()
    stor.mkdir()
    logs.mkdir()
    cfg_file = cfg_dir / "config.yaml"
    cfg_file.write_text("dashboard:\n  port: 9091\n", encoding="utf-8")

    # Test permission enforcement on config dir (0750) and config file (0640)
    cmd = (
        f'source "{REPO_ROOT / "scripts" / "_common.sh"}" && '
        f'DRY_RUN=0 && '
        f'ensure_runtime_permissions "{user}" "{inst}" "{cfg_dir}" "{cfg_file}" "{stor}" "{logs}" && '
        f'read_dashboard_port "{cfg_file}"'
    )
    res = subprocess.run(["bash", "-c", cmd], capture_output=True, text=True, check=False)
    assert res.returncode == 0, res.stderr
    assert res.stdout.strip() == "9091"
    assert stat.S_IMODE(cfg_dir.stat().st_mode) == 0o750
    assert stat.S_IMODE(cfg_file.stat().st_mode) == 0o640
