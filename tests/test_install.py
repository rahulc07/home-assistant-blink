"""Run the installer against local files; no network and no Home Assistant."""

import os
import subprocess
import tarfile
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).parents[1]


@pytest.fixture
def run(tmp_path):
    config, tools = tmp_path / "config", tmp_path / "bin"
    config.mkdir()
    tools.mkdir()
    (config / "configuration.yaml").touch()
    archive = tmp_path / "source.tar.gz"
    with tarfile.open(archive, "w:gz") as tar:
        tar.add(
            ROOT / "custom_components/blink_security",
            "home-assistant-blink-master/custom_components/blink_security",
        )
    # Stand-ins: "download" copies the archive, "ha" records the restart.
    scripts = {"wget": 'cp "$5" "$4"', "ha": f'echo "$@" > {tmp_path}/restarted'}
    for name, body in scripts.items():
        (tools / name).write_text(f"#!/bin/sh\n{body}\n")
        (tools / name).chmod(0o755)

    def install(source=archive, **extra):
        env = {
            "PATH": f"{tools}:{os.environ['PATH']}",
            "HOME": str(tmp_path),
            "BLINK_CONFIG": str(config),
            "BLINK_SOURCE": str(source),
            **extra,
        }
        return subprocess.run(
            ["sh"],
            input=(ROOT / "install.sh").read_text(),
            env=env,
            cwd=tmp_path,
            capture_output=True,
            text=True,
            check=False,
        )

    return SimpleNamespace(
        install=install, config=config, restarted=tmp_path / "restarted"
    )


def test_install_and_update(run):
    other = run.config / "custom_components/other"
    other.mkdir(parents=True)
    target = run.config / "custom_components/blink_security"
    for _ in range(2):
        result = run.install()
        assert result.returncode == 0, result.stderr
        assert (target / "manifest.json").exists()
        assert (target / "blink-immis.pem").exists()
        (target / "stale.py").touch()  # Must be gone after the update.
    run.install()
    assert not (target / "stale.py").exists()
    assert sorted(p.name for p in target.parent.iterdir()) == [
        "blink_security",
        "other",
    ]
    assert run.restarted.read_text() == "core restart\n"


def test_bad_download_keeps_the_old_version(run, tmp_path):
    assert run.install().returncode == 0
    run.restarted.unlink()
    page = tmp_path / "error.html"
    page.write_text("<html>")
    for source in (page, tmp_path / "missing"):
        result = run.install(source)
        assert result.returncode != 0
        assert "Nothing was changed" in result.stderr
    target = run.config / "custom_components/blink_security"
    assert (target / "manifest.json").exists()
    assert not run.restarted.exists()


def test_config_folder_not_found(run):
    result = run.install(BLINK_CONFIG="")
    assert result.returncode != 0
    assert "config folder was not found" in result.stderr
