"""Regression tests for the issues found in the first review round."""
import io
import json
import os
import stat

import pytest

from output_compression import mcp_server, setup_config as sc
from output_compression.apply import ApplyError, Workspace, looks_like_cf, to_apply_patch
from output_compression.hooks.__main__ import main
from support import apply_patch_text

REP = "%rep pkg/util.py ~def old_name\ndef new_name(x):\n%end\n"


def pre(project, content, tool="Write", fp=None):
    payload = {"cwd": str(project), "tool_name": tool, "tool_use_id": "toolu_r",
               "tool_input": {"file_path": str(project / (fp or "pkg/util.py")), "content": content}}
    import contextlib
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        code = main(["claude-pre"], io.StringIO(json.dumps(payload)))
    return code, (json.loads(buf.getvalue()) if buf.getvalue().strip() else None)


@pytest.mark.parametrize("wrapped", [
    "```\n" + REP + "```\n",
    "```text\n" + REP + "```",
    "  " + REP,
    "\ufeff" + REP,
])
def test_fenced_indented_or_bom_cf_is_denied_not_written(project, wrapped):
    assert looks_like_cf(wrapped)
    code, out = pre(project, wrapped)
    assert code == 0 and out["hookSpecificOutput"]["permissionDecision"] == "deny"


def test_leading_blank_lines_are_fine(project):
    code, out = pre(project, "\n\n   \n" + REP)
    assert code == 0 and "updatedInput" in out["hookSpecificOutput"]


def test_plain_code_mentioning_directives_is_untouched(project):
    assert not looks_like_cf("# doc\n```\n%rep a.py 1\n%end\n```\n")
    assert not looks_like_cf("```python\nprint(1)\n```\n")
    assert pre(project, "x = 1\n") == (0, None)


@pytest.mark.parametrize("target", [".claude/settings.json", ".codex/hooks.json", ".mcp.json", ".env", ".env.local",
                                    ".ssh/config", ".github/workflows/ci.yml", ".Claude/x", "sub/.aws/credentials"])
def test_protected_paths_are_refused(project, target):
    with pytest.raises(ApplyError, match="refusing"):
        Workspace(project).apply_program(f"%new {target}\nx\n%end\n")
    assert not (project / target).exists()


def test_dot_git_is_refused_case_insensitively(project):
    with pytest.raises(ApplyError):
        Workspace(project).apply_program("%new .Git/config\nx\n%end\n")


@pytest.mark.parametrize("path", ["./pkg/util.py", "pkg//util.py", "pkg/./util.py", "pkg/sub/../util.py"])
def test_path_aliases_are_refused(project, path):
    before = (project / "pkg/util.py").read_text()
    with pytest.raises(Exception):
        Workspace(project).apply_program(f"%rep {path} ~def helper(y)\ndef helper(z):\n%end\n")
    assert (project / "pkg/util.py").read_text() == before


def test_two_aliases_of_one_file_cannot_both_win(project):
    prog = "%rep pkg/util.py ~def helper(y)\nA\n%end\n%rep ./pkg/util.py ~def helper(y)\nB\n%end\n"
    with pytest.raises(Exception):
        Workspace(project).apply_program(prog)


def test_new_files_get_umask_mode_not_0600(project):
    old = os.umask(0o022)
    try:
        Workspace(project).apply_program("%new fresh.py\nX = 1\n%end\n")
    finally:
        os.umask(old)
    assert stat.S_IMODE((project / "fresh.py").stat().st_mode) == 0o644


def test_state_files_are_private(project):
    pre(project, REP)
    from output_compression.hooks import common
    d = common.state_dir()
    assert stat.S_IMODE(d.stat().st_mode) == 0o700
    f = next(d.glob("*.json"))
    assert stat.S_IMODE(f.stat().st_mode) == 0o600


def test_codex_patch_in_repetitive_code_hits_the_right_site(project):
    block = "def f():\n    a = 1\n    b = 2\n    c = 3\n    d = 4\n    return a\n\n\n"
    (project / "rep.py").write_text(block * 3)
    prog = "%rep rep.py 21\n    d = 99\n%end\n"        # 3rd copy's "d = 4" line (line 21)
    ws = Workspace(project)
    plan = ws.plan(prog)
    patch = to_apply_patch(plan)
    got = apply_patch_text(patch, {"rep.py": (project / "rep.py").read_text()})["rep.py"]
    assert got == plan.changed[0].new
    assert got.count("d = 99") == 1 and got.splitlines()[20] == "    d = 99"


def test_codex_final_newline_only_change_is_an_error(project):
    (project / "nl.txt").write_text("a\nb")
    plan = Workspace(project).plan("%new nl.txt\na\nb\n%end\n")
    assert plan.changed                                    # %new always ends the file with a newline
    with pytest.raises(ApplyError, match="final newline"):
        to_apply_patch(plan)


def test_mcp_survives_bad_shapes():
    for msg in ({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": "nope"},
                {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "apply_compact", "arguments": "x"}},
                {"jsonrpc": "2.0", "id": 3, "method": "initialize", "params": 5}):
        out = io.StringIO()
        mcp_server.serve(io.StringIO(json.dumps(msg) + "\n"), out)
        resp = json.loads(out.getvalue())
        assert resp["id"] == msg["id"] and ("error" in resp or resp["result"].get("isError") is True or "protocolVersion" in resp["result"])


def test_symlinked_config_file_keeps_its_link(tmp_path):
    real = tmp_path / "dotfiles" / "settings.json"
    real.parent.mkdir()
    real.write_text(json.dumps({"model": "x"}))
    link = tmp_path / ".claude" / "settings.json"
    link.parent.mkdir()
    os.symlink(real, link)
    sc.hooks_install("claude", link, "/py", stamp="20261127-120000")
    assert link.is_symlink() and "output_compression.hooks" in real.read_text()
    sc.hooks_uninstall(link, stamp="20261127-130000")
    assert link.is_symlink() and json.loads(real.read_text()) == {"model": "x"}


# ---- Opus review: %rm combined with a write of the same file -------------------------------------
@pytest.mark.parametrize("prog", [
    "%rm a.py\n%new a.py\nX\n%end\n",          # rm then new: would have been written, then deleted
    "%new a.py\nX\n%end\n%rm a.py\n",          # new then rm
    "%rep a.py ~b\nB\n%end\n%rm a.py\n",       # edit then rm: inconsistent Update + Delete patch
])
def test_rm_and_write_same_file_rejected(tmp_path, prog):
    from output_compression.decoder import CFError
    (tmp_path / "a.py").write_text("a\nb\nc\n")
    ws = Workspace(tmp_path)
    with pytest.raises(CFError):
        ws.plan(prog)
    with pytest.raises(CFError):
        ws.apply_program(prog)
    assert (tmp_path / "a.py").read_text() == "a\nb\nc\n"


def test_rm_alone_and_new_alone_still_work(tmp_path):
    (tmp_path / "a.py").write_text("a\n")
    ws = Workspace(tmp_path)
    ws.apply_program("%new a.py\nX\n%end\n")
    assert (tmp_path / "a.py").read_text() == "X\n"
    ws.apply_program("%rm a.py\n")
    assert not (tmp_path / "a.py").exists()
