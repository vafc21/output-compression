import json
import os
import subprocess
from pathlib import Path

from test_install_sh import INSTALL, make_stub


def test_claude_config_dir_is_honored(tmp_path):
    home = tmp_path / "home"; home.mkdir()
    cfg = tmp_path / "elsewhere"; cfg.mkdir()
    stubs = tmp_path / "bin"; stubs.mkdir()
    make_stub(stubs / "claude", log=tmp_path / "log")
    env = {k: v for k, v in os.environ.items() if k not in ("CODEX_HOME", "PYTHONPATH", "OUTPUT_COMPRESSION_HOME")}
    keep = [d for d in env["PATH"].split(os.pathsep) if d and not any(os.access(os.path.join(d, t), os.X_OK) for t in ("claude", "codex"))]
    env.update(HOME=str(home), CLAUDE_CONFIG_DIR=str(cfg), PATH=os.pathsep.join([str(stubs), *keep]))
    r = subprocess.run(["bash", str(INSTALL), "--claude-only"], capture_output=True, text=True, env=env, timeout=300)
    assert r.returncode == 0, r.stdout + r.stderr
    assert (cfg / "settings.json").exists() and not (home / ".claude").exists()
    r = subprocess.run(["bash", str(INSTALL), "--uninstall"], capture_output=True, text=True, env=env, timeout=300)
    assert r.returncode == 0 and not (cfg / "settings.json").exists()
