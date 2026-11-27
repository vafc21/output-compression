import os

import pytest


@pytest.fixture(autouse=True)
def _isolate_state(tmp_path, monkeypatch):
    """Hook hand-off files and HOME never touch the real home directory during tests."""
    monkeypatch.setenv("OUTPUT_COMPRESSION_STATE_DIR", str(tmp_path / "_state"))
    monkeypatch.setenv("HOME", str(tmp_path / "_home"))
    monkeypatch.delenv("CODEX_HOME", raising=False)
    monkeypatch.delenv("OUTPUT_COMPRESSION_ROOT", raising=False)
    os.makedirs(tmp_path / "_home", exist_ok=True)


@pytest.fixture
def project(tmp_path):
    """A small throwaway project directory with made-up files."""
    root = tmp_path / "proj"
    (root / "pkg").mkdir(parents=True)
    (root / "pkg" / "util.py").write_text(
        "def old_name(x):\n    return x + 1\n\n\ndef helper(y):\n    return y * 2\n\n\ndef tail():\n    return None\n",
        encoding="utf-8",
    )
    (root / "README.md").write_text("# demo\n\nhello\n", encoding="utf-8")
    return root
