"""Run install.sh end to end against a throwaway HOME with fake claude/codex stubs on PATH.

Never touches the real home: HOME points at a temp dir, CODEX_HOME is unset, and every test asserts it.
"""
import json
import os
import shutil
import stat
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
INSTALL = REPO / "install.sh"
REAL_HOME = os.path.expanduser("~")

pytestmark = pytest.mark.skipif(shutil.which("bash") is None, reason="bash needed")


def make_stub(path: Path, version="2.1.323 (Claude Code)", log=None):
    body = f"""#!/bin/sh
if [ "$1" = "--version" ]; then echo "{version}"; exit 0; fi
echo "$0 $*" >> "{log}"
exit 0
"""
    path.write_text(body)
    path.chmod(path.stat().st_mode | stat.S_IEXEC)


@pytest.fixture
def box(tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    stubs = tmp_path / "stubs"
    stubs.mkdir()
    log = tmp_path / "stub.log"
    log.write_text("")
    assert str(home) != REAL_HOME and not str(home).startswith(REAL_HOME + os.sep + ".claude")

    class Box:
        pass

    b = Box()
    b.home, b.stubs, b.log = home, stubs, log

    def run(*args, tools=("claude", "codex"), version="2.1.323 (Claude Code)"):
        for t in ("claude", "codex"):
            if (stubs / t).exists():
                (stubs / t).unlink()
        for t in tools:
            make_stub(stubs / t, version=version if t == "claude" else "codex-cli 0.0.0", log=log)
        env = {k: v for k, v in os.environ.items() if k not in ("CODEX_HOME", "CLAUDE_CONFIG_DIR", "PYTHONPATH", "OUTPUT_COMPRESSION_HOME")}
        env["HOME"] = str(home)
        # drop any directory holding a real claude/codex so only the stubs are visible
        keep = [d for d in env["PATH"].split(os.pathsep)
                if d and not any(os.access(os.path.join(d, t), os.X_OK) for t in ("claude", "codex"))]
        env["PATH"] = os.pathsep.join([str(stubs), *keep])
        return subprocess.run(["bash", str(INSTALL), *args], capture_output=True, text=True, env=env, timeout=300)

    b.run = run
    b.settings = home / ".claude" / "settings.json"
    b.claude_md = home / ".claude" / "CLAUDE.md"
    b.hooks = home / ".codex" / "hooks.json"
    b.agents = home / ".codex" / "AGENTS.md"
    b.data = home / ".local" / "share" / "output-compression"

    def seed():
        (home / ".claude").mkdir()
        (home / ".codex").mkdir()
        b.settings.write_text(json.dumps({"model": "fictional-model", "permissions": {"allow": ["Bash(echo:*)"]},
            "hooks": {"PreToolUse": [{"matcher": "Bash", "hooks": [{"type": "command", "command": "/usr/bin/true"}]}]}}, indent=2))
        b.claude_md.write_text("# fictional notes\n\nbe nice\n")
        b.hooks.write_text(json.dumps({"hooks": {"Stop": [{"hooks": [{"type": "command", "command": "echo bye"}]}]}}))
        b.agents.write_text("# fictional agents file\n")

    b.seed = seed
    return b


def ours(path):
    doc = json.loads(path.read_text())
    return [h for ev in doc["hooks"].values() for g in ev for h in g["hooks"] if "output_compression.hooks" in h["command"]]


def test_dry_run_changes_nothing(box):
    box.seed()
    snap = {p: p.read_bytes() for p in (box.settings, box.claude_md, box.hooks, box.agents)}
    r = box.run("--dry-run")
    assert r.returncode == 0, r.stderr
    assert "dry run" in r.stdout and "would update" in r.stdout and "[dry-run] would: create venv" in r.stdout
    assert {p: p.read_bytes() for p in snap} == snap
    assert not box.data.exists()
    assert not list(box.home.rglob("*.bak-output-compression-*"))


def test_full_cycle_install_twice_uninstall(box):
    box.seed()
    seeded_settings = json.loads(box.settings.read_text())

    r = box.run()
    assert r.returncode == 0, r.stdout + r.stderr
    assert "restart" in r.stdout.lower() and "/hooks" in r.stdout
    vpy = box.data / "venv" / "bin" / "python"
    assert vpy.exists()
    for f in (box.settings, box.hooks):
        entries = ours(f)
        assert len(entries) == 2 and all(h["command"].startswith(f'"{vpy}" -m output_compression.hooks') for h in entries)
    assert ours(box.settings)[0].get("onFailure") == "block"
    assert box.claude_md.read_text().startswith("# fictional notes") and "output-compression:begin" in box.claude_md.read_text()
    assert "output-compression:begin" in box.agents.read_text()
    backups = sorted(p.name for p in box.home.rglob("*.bak-output-compression-*"))
    assert len(backups) == 4 and all(len(n.rsplit("-", 2)[-2]) == 8 for n in backups)

    # the installed copy really works, away from the repo checkout, with no PYTHONPATH
    (box.home / "proj").mkdir()
    payload = {"cwd": str(box.home / "proj"), "tool_name": "Write", "tool_use_id": "toolu_x",
               "tool_input": {"file_path": str(box.home / "proj" / "a.py"), "content": "%new a.py\nX = 1\n%end\n"}}
    cmd = ours(box.settings)[0]["command"]
    out = subprocess.run(cmd, shell=True, input=json.dumps(payload), capture_output=True, text=True, cwd="/",
                         env={"PATH": os.environ["PATH"], "HOME": str(box.home)}, timeout=60)
    assert out.returncode == 0, out.stderr
    assert json.loads(out.stdout)["hookSpecificOutput"]["updatedInput"]["content"] == "X = 1\n"

    # second run: still one entry per event, no new backups, same bytes
    snap = {p: p.read_bytes() for p in (box.settings, box.claude_md, box.hooks, box.agents)}
    r = box.run()
    assert r.returncode == 0, r.stdout + r.stderr
    assert {p: p.read_bytes() for p in snap} == snap
    assert len(ours(box.settings)) == 2 and len(ours(box.hooks)) == 2
    assert sorted(p.name for p in box.home.rglob("*.bak-output-compression-*")) == backups

    r = box.run("--uninstall")
    assert r.returncode == 0, r.stdout + r.stderr
    after = json.loads(box.settings.read_text())
    assert after == seeded_settings
    assert box.claude_md.read_text() == "# fictional notes\n\nbe nice\n"
    assert json.loads(box.hooks.read_text()) == {"hooks": {"Stop": [{"hooks": [{"type": "command", "command": "echo bye"}]}]}}
    assert box.agents.read_text() == "# fictional agents file\n"
    assert not box.data.exists()
    assert sorted(p.name for p in box.home.rglob("*.bak-output-compression-*"))   # backups are left in place


def test_fresh_home_creates_files_and_uninstall_deletes_them(box):
    r = box.run()
    assert r.returncode == 0, r.stdout + r.stderr
    assert box.settings.exists() and box.hooks.exists() and box.claude_md.exists() and box.agents.exists()
    r = box.run("--uninstall")
    assert r.returncode == 0, r.stdout + r.stderr
    assert not any(p.exists() for p in (box.settings, box.hooks, box.claude_md, box.agents, box.data))


def test_claude_only_and_codex_only(box):
    r = box.run("--claude-only")
    assert r.returncode == 0 and box.settings.exists() and not box.hooks.exists() and not box.agents.exists()
    r = box.run("--uninstall", "--claude-only")
    assert r.returncode == 0 and not box.settings.exists() and box.data.exists()   # shared venv stays for partial uninstall
    r = box.run("--codex-only")
    assert r.returncode == 0 and box.hooks.exists() and not box.settings.exists()
    assert box.run("--uninstall").returncode == 0 and not box.data.exists()


def test_only_flag_with_missing_tool_fails(box):
    r = box.run("--claude-only", tools=("codex",))
    assert r.returncode == 1 and "'claude' is not on PATH" in r.stderr
    r = box.run("--codex-only", tools=("claude",))
    assert r.returncode == 1 and "'codex' is not on PATH" in r.stderr
    assert not box.data.exists() and not box.settings.exists()
    assert box.run("--claude-only", "--codex-only").returncode == 2


def test_neither_tool_installs_package_only(box):
    r = box.run(tools=())
    assert r.returncode == 0 and "Python package only" in r.stdout
    assert (box.data / "venv" / "bin" / "python").exists() and not box.settings.exists()


def test_old_claude_gets_a_warning_and_no_onfailure(box):
    r = box.run("--claude-only", version="2.1.200 (Claude Code)")
    assert r.returncode == 0 and "older than 2.1.295" in r.stderr
    assert "onFailure" not in ours(box.settings)[0]


def test_with_mcp_registers_and_unregisters_through_the_cli(box):
    r = box.run("--with-mcp", "--claude-only")
    assert r.returncode == 0, r.stdout + r.stderr
    log = box.log.read_text()
    assert f"mcp add --scope user --transport stdio output-compression -- {box.data}/venv/bin/python -m output_compression.mcp_server" in log
    r = box.run("--uninstall")
    assert "mcp remove --scope user output-compression" in box.log.read_text().split("mcp add")[1]


def test_broken_settings_json_aborts_without_touching_it(box):
    (box.home / ".claude").mkdir()
    box.settings.write_text("{ broken")
    r = box.run("--claude-only")
    assert r.returncode != 0 and "not valid JSON" in r.stderr
    assert box.settings.read_text() == "{ broken"


def test_unknown_option(box):
    assert box.run("--bogus").returncode == 2
