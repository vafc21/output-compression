"""Fail-open hooks, the doctor (./install.sh --check), prerequisite messages and plain output.

Installer tests run against a throwaway HOME with stub claude/codex programs; the real home is never used.
"""
import contextlib
import io
import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

from output_compression import doctor
from output_compression.hooks import __main__ as hooks_main
from output_compression.hooks import claude, codex
from test_install_sh import INSTALL, REAL_HOME, make_stub

CF = "%rep pkg/util.py ~def old_name\ndef new_name(x):\n%end\n"


@pytest.fixture
def proj(tmp_path, monkeypatch):
    p = tmp_path / "proj"
    (p / "pkg").mkdir(parents=True)
    (p / "pkg" / "util.py").write_text("def old_name(x):\n    return x\n")
    monkeypatch.setenv("OUTPUT_COMPRESSION_STATE_DIR", str(tmp_path / "state"))
    return p


def call(name, payload):
    buf, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(err):
        code = hooks_main.main([name], io.StringIO(payload if isinstance(payload, str) else json.dumps(payload)))
    return code, (json.loads(buf.getvalue()) if buf.getvalue().strip() else None), err.getvalue()


def write(proj, content, fp="pkg/util.py"):
    return {"cwd": str(proj), "tool_name": "Write", "tool_use_id": "toolu_f",
            "tool_input": {"file_path": str(proj / fp), "content": content}}


# ---------------------------------------------------------------- fail-open hook script
def boom(_payload):
    raise RuntimeError("simulated decoder crash")


@pytest.mark.parametrize("name", ["claude-pre", "claude-post", "codex-pre", "codex-post"])
def test_crashing_hook_lets_a_normal_edit_through(proj, monkeypatch, name):
    monkeypatch.setitem(hooks_main.HANDLERS, name, boom)
    if name.startswith("claude"):
        payload = write(proj, "print('hello')\n", fp="b.py")
    else:
        payload = {"cwd": str(proj), "tool_name": "apply_patch", "tool_use_id": "t",
                   "tool_input": {"command": "*** Begin Patch\n*** Add File: b.py\n+x\n*** End Patch\n"}}
    code, out, err = call(name, payload)
    assert (code, out) == (0, None)                       # no answer, exit 0: the tool call goes ahead unchanged
    assert "go ahead unchanged" in err and "Traceback" not in err


@pytest.mark.parametrize("name,payload_fn", [
    ("claude-pre", lambda p: write(p, CF)),
    ("codex-pre", lambda p: {"cwd": str(p), "tool_name": "apply_patch", "tool_use_id": "t", "tool_input": {"command": CF}}),
])
def test_crashing_hook_still_refuses_a_compact_program(proj, monkeypatch, name, payload_fn):
    monkeypatch.setitem(hooks_main.HANDLERS, name, boom)
    code, out, _ = call(name, payload_fn(proj))
    assert code == 0 and out["hookSpecificOutput"]["permissionDecision"] == "deny"
    assert "simulated decoder crash" in out["hookSpecificOutput"]["permissionDecisionReason"]
    assert (proj / "pkg" / "util.py").read_text() == "def old_name(x):\n    return x\n"


def test_internal_error_inside_pre_denies_cf_and_passes_plain(proj, monkeypatch):
    def broken_ws(_payload):
        raise OSError("disk on fire")
    monkeypatch.setattr(claude.common, "workspace_for", broken_ws)
    assert call("claude-pre", write(proj, CF))[1]["hookSpecificOutput"]["permissionDecision"] == "deny"
    assert call("claude-pre", write(proj, "x = 1\n", fp="b.py"))[:2] == (0, None)
    monkeypatch.setattr(codex.common, "workspace_for", broken_ws)
    cf = {"cwd": str(proj), "tool_name": "apply_patch", "tool_input": {"command": CF}}
    assert call("codex-pre", cf)[1]["hookSpecificOutput"]["permissionDecision"] == "deny"


@pytest.mark.parametrize("bad", ["not json", "[1]", ""])
def test_unreadable_input_fails_open(bad):
    for name in ("claude-pre", "codex-pre", "claude-post", "codex-post"):
        code, out, err = call(name, bad)
        assert (code, out) == (0, None) and "Traceback" not in err


def test_malformed_cf_is_still_refused_and_never_written(proj):
    for prog in ("%rep pkg/util.py ~no_such_line\nx\n%end\n", "%rep pkg/util.py ~def old_name\nunterminated\n", "%rpe pkg/util.py ~def old_name\nx\n%end\n"):
        code, out, _ = call("claude-pre", write(proj, prog))
        assert code == 0 and out["hookSpecificOutput"]["permissionDecision"] == "deny"
        assert "updatedInput" not in out["hookSpecificOutput"]
    assert (proj / "pkg" / "util.py").read_text() == "def old_name(x):\n    return x\n"


def test_missing_venv_python_is_a_non_blocking_failure(tmp_path):
    """The hook command of a deleted venv cannot start. Without onFailure "block" (which we no longer set),
    Claude Code and Codex treat that as a non-blocking error. Exit 2 would block, so it must not be 2."""
    from output_compression import setup_config as sc
    hooks = sc.desired_hooks("claude", str(tmp_path / "gone" / "bin" / "python"))
    for _event, (_m, h) in hooks.items():
        assert "onFailure" not in h
        r = subprocess.run(h["command"], shell=True, input="{}", capture_output=True, text=True, timeout=30)
        assert r.returncode not in (0, 2)


# ---------------------------------------------------------------- doctor (unit)
def test_doctor_flags_an_old_blocking_entry(tmp_path, capsys):
    s = tmp_path / "settings.json"
    py = "/x/venv/bin/python"
    s.write_text(json.dumps({"hooks": {
        "PreToolUse": [{"matcher": "Write|Edit", "hooks": [{"type": "command", "command": f'"{py}" -m output_compression.hooks claude-pre', "onFailure": "block"}]}],
        "PostToolUse": [{"matcher": "Write|Edit", "hooks": [{"type": "command", "command": f'"{py}" -m output_compression.hooks claude-post'}]}]}}))
    r = doctor.Report(color=False)
    doctor.check_hooks(r, "Claude Code", s, py, {"PreToolUse": "claude-pre", "PostToolUse": "claude-post"}, "Write|Edit")
    assert len(r.problems) == 1 and "onFailure" in r.problems[0][0] and "./install.sh again" in r.problems[0][1]


def test_doctor_missing_python_gives_a_fix(tmp_path, capsys):
    code = doctor.main(["--python", str(tmp_path / "nope"), "--manifest", str(tmp_path / "m.json")])
    out = capsys.readouterr().out
    assert code == 1 and "private Python is missing" in out and "How to fix" in out and "run ./install.sh" in out


# ---------------------------------------------------------------- installer: --check, prerequisites, output
def clean_path():
    return [d for d in os.environ["PATH"].split(os.pathsep)
            if d and not any(os.access(os.path.join(d, t), os.X_OK) for t in ("claude", "codex"))]


@pytest.fixture
def inst(tmp_path):
    home = tmp_path / "home"; home.mkdir()
    stubs = tmp_path / "stubs"; stubs.mkdir()
    assert str(home) != REAL_HOME
    for t in ("claude", "codex"):
        make_stub(stubs / t, version="2.1.330 (Claude Code)" if t == "claude" else "codex-cli 0.0.0", log=tmp_path / "log")

    def run(*args, extra_env=None, shell="bash", path=None):
        env = {k: v for k, v in os.environ.items()
               if k not in ("CODEX_HOME", "CLAUDE_CONFIG_DIR", "PYTHONPATH", "OUTPUT_COMPRESSION_HOME", "NO_COLOR", "PYTHON")}
        env.update(HOME=str(home), PATH=os.pathsep.join(path if path is not None else [str(stubs), *clean_path()]))
        env.update(extra_env or {})
        return subprocess.run([shell, str(INSTALL), *args], capture_output=True, text=True, env=env, timeout=300)

    class I:
        pass
    i = I()
    i.home, i.stubs, i.run = home, stubs, run
    i.settings = home / ".claude" / "settings.json"
    i.data = home / ".local" / "share" / "output-compression"
    return i


def test_check_before_install_says_how_to_fix(inst):
    r = inst.run("--check")
    assert r.returncode == 1 and "not installed" in r.stderr and "How to fix: run ./install.sh" in r.stderr
    assert "Traceback" not in r.stderr + r.stdout and not inst.data.exists()


def test_install_runs_the_check_and_check_detects_breakage(inst):
    r = inst.run()
    assert r.returncode == 0, r.stdout + r.stderr
    assert "Step 4: Testing that it works" in r.stdout and "Everything looks good" in r.stdout and "All done!" in r.stdout
    for flag in ("--check", "--doctor"):
        r = inst.run(flag)
        assert r.returncode == 0 and "Everything looks good" in r.stdout and "Claude Code, Codex" in r.stdout
    settings_before = inst.settings.read_bytes()
    assert inst.run("--check").returncode == 0 and inst.settings.read_bytes() == settings_before   # check changes nothing

    # a broken private python is reported with a fix
    vpy = inst.data / "venv" / "bin" / "python"
    vpy.rename(vpy.with_name("python.moved"))
    r = inst.run("--check")
    assert r.returncode == 1 and "private Python is missing" in r.stdout and "How to fix" in r.stdout
    assert "Traceback" not in r.stdout + r.stderr
    vpy.with_name("python.moved").rename(vpy)

    # a hook entry removed by hand is reported
    doc = json.loads(inst.settings.read_text())
    del doc["hooks"]["PostToolUse"]
    inst.settings.write_text(json.dumps(doc))
    r = inst.run("--check")
    assert r.returncode == 1 and "PostToolUse hook is missing" in r.stdout and "./install.sh again" in r.stdout
    # and a re-install repairs it
    assert inst.run().returncode == 0 and inst.run("--check").returncode == 0
    assert inst.run("--uninstall").returncode == 0 and not inst.data.exists()


def test_neither_tool_explains_what_to_do(inst):
    r = inst.run(path=clean_path())
    assert r.returncode == 0, r.stdout + r.stderr
    assert "Neither Claude Code nor Codex was found" in r.stdout and "run ./install.sh again" in r.stdout
    assert "https://code.claude.com/docs/en/setup" in r.stdout and "Half done" in r.stdout
    assert not inst.settings.exists() and (inst.data / "venv" / "bin" / "python").exists()


def test_python_too_old_or_missing_is_explained(inst, tmp_path):
    old = tmp_path / "python3.8"
    old.write_text('#!/bin/sh\nif [ "$1" = "-V" ]; then echo "Python 3.8.18"; exit 0; fi\nexit 1\n')
    old.chmod(0o755)
    r = inst.run(extra_env={"PYTHON": str(old)})
    assert r.returncode == 1 and "Python 3.10 or newer is needed" in r.stderr and "Python 3.8.18" in r.stderr
    assert "How to fix:" in r.stderr and "PYTHON=python3.12" in r.stderr
    r = inst.run(extra_env={"PYTHON": str(tmp_path / "no-such-python")})
    assert r.returncode == 1 and "Python 3 was not found" in r.stderr and "How to fix:" in r.stderr
    assert not inst.data.exists() and not inst.settings.exists()   # nothing changed


def test_not_bash_is_explained(inst):
    if shutil.which("sh") is None:
        pytest.skip("no sh")
    r = inst.run(shell="sh")
    assert r.returncode == 1 and "needs bash" in r.stderr and not inst.data.exists()


def test_no_stack_trace_for_a_non_utf8_instructions_file(inst):
    (inst.home / ".claude").mkdir()
    (inst.home / ".claude" / "CLAUDE.md").write_bytes(b"\xff\xfe broken \xff\n")
    r = inst.run("--claude-only")
    assert r.returncode != 0 and "Traceback" not in r.stderr
    assert "not UTF-8" in r.stderr and "Something went wrong while: connecting Claude Code" in r.stderr
    assert (inst.home / ".claude" / "CLAUDE.md").read_bytes() == b"\xff\xfe broken \xff\n"


def test_plain_output_without_a_terminal_or_with_no_color(inst):
    r = inst.run("--dry-run")
    assert r.returncode == 0 and "\033[" not in r.stdout + r.stderr and "Step 1: Checking your computer" in r.stdout
    assert "Claude Code: found" in r.stdout and "Codex: found" in r.stdout
    r = inst.run("--dry-run", extra_env={"NO_COLOR": "1"})
    assert "\033[" not in r.stdout + r.stderr
