"""Verify top-level xirang/ran --version flag."""
import subprocess
import sys


def test_cli_version_flag():
    r = subprocess.run([sys.executable, "-m", "xirang.cli", "--version"], capture_output=True, text=True)
    assert r.returncode == 0
    assert "0.7.5" in (r.stdout + r.stderr)
