"""Hook stdin/stdout contract, as documented at code.claude.com/docs/en/hooks and learn.chatgpt.com/docs/hooks."""
import io
import json
import os
import subprocess
import sys

import pytest

from output_compression.hooks.__main__ import main
from support import apply_patch_text

UTIL = "pkg/util.py"
REP = "%rep pkg/util.py ~def old_name\ndef new_name(x):\n%end\n"


def run_hook(name, payload):
    """Run a hook in-process like the CLI does; returns (exit_code, parsed_stdout_or_None)."""
    stdin = io.StringIO(payload if isinstance(payload, str) else json.dumps(payload))
    import contextlib

    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        code = main([name], stdin)
    out = buf.getvalue().strip()
    return code, (json.loads(out) if out else None)


def claude_payload(project, tool, tool_input, tool_use_id="toolu_01", event="PreToolUse", **extra):
    return {"session_id": "s", "cwd": str(project), "hook_event_name": event, "tool_name": tool,
            "tool_input": tool_input, "tool_use_id": tool_use_id, **extra}


def hso(out):
    return out["hookSpecificOutput"]


# ------------------------------------------------------------------ Claude Code PreToolUse
def test_claude_write_new_file_is_expanded(project):
    prog = "%new pkg/models.py\n!fut\n!frm dataclasses|dataclass\n!dc Item|sku:str;qty:int=0\n%end\n"
    inp = {"file_path": str(project / "pkg/models.py"), "content": prog}
    code, out = run_hook("claude-pre", claude_payload(project, "Write", inp))
    assert code == 0
    h = hso(out)
    assert h["hookEventName"] == "PreToolUse"
    assert "permissionDecision" not in h                      # normal permission flow still applies
    new = h["updatedInput"]
    assert new["file_path"] == inp["file_path"]
    assert "from __future__ import annotations" in new["content"]
    assert "class Item:" in new["content"] and "%new" not in new["content"] and "!dc" not in new["content"]
    assert not (project / "pkg/models.py").exists()           # the hook itself writes nothing


def test_claude_write_rewrite_of_existing_file_keeps_the_rest(project):
    inp = {"file_path": str(project / UTIL), "content": REP}
    code, out = run_hook("claude-pre", claude_payload(project, "Write", inp))
    content = hso(out)["updatedInput"]["content"]
    assert content.startswith("def new_name(x):\n    return x + 1\n")
    assert "def helper(y):" in content and "def tail():" in content
    assert (project / UTIL).read_text().startswith("def old_name")  # untouched on disk


def test_claude_edit_is_rewritten_to_a_working_old_new_pair(project):
    before = (project / UTIL).read_text()
    inp = {"file_path": str(project / UTIL), "old_string": "cf", "new_string": REP, "replace_all": False}
    code, out = run_hook("claude-pre", claude_payload(project, "Edit", inp))
    new = hso(out)["updatedInput"]
    assert new["replace_all"] is False and new["file_path"] == inp["file_path"]
    assert before.count(new["old_string"]) == 1               # what the Edit tool needs
    assert before.replace(new["old_string"], new["new_string"]).startswith("def new_name(x):")
    assert "%rep" not in new["new_string"]


def test_claude_edit_creating_a_new_file(project):
    inp = {"file_path": str(project / "n.py"), "old_string": "", "new_string": "%new n.py\nA = 1\n%end\n"}
    code, out = run_hook("claude-pre", claude_payload(project, "Edit", inp))
    new = hso(out)["updatedInput"]
    assert new["old_string"] == "" and new["new_string"] == "A = 1\n"


@pytest.mark.parametrize("tool,inp", [
    ("Write", {"file_path": "/x/a.py", "content": "import os\n\nprint(1)\n"}),
    ("Write", {"file_path": "/x/a.md", "content": "# Title\n\n%matplotlib inline is a magic\n"}),
    ("Write", {"file_path": "/x/a.py", "content": "x = '%new foo'\n"}),
    ("Write", {"file_path": "/x/a.txt", "content": ""}),
    ("Edit", {"file_path": "/x/a.py", "old_string": "a", "new_string": "b"}),
    ("Edit", {"file_path": "/x/a.py", "old_string": "a", "new_string": "*** Begin Patch\n"}),
    ("Bash", {"command": "%new a.py"}),
    ("Read", {"file_path": "/x/a.py"}),
])
def test_claude_non_cf_input_passes_through_silently(project, tool, inp):
    code, out = run_hook("claude-pre", claude_payload(project, tool, inp))
    assert (code, out) == (0, None)


def test_claude_non_cf_with_weird_shapes_is_still_a_pass_through(project):
    for ti in (None, [], {"content": 5}, {"content": None}, {}):
        code, out = run_hook("claude-pre", claude_payload(project, "Write", ti))
        assert (code, out) == (0, None)


@pytest.mark.parametrize("prog", [
    "%rep pkg/util.py ~def old_name\ndef new_name(x):\n",                        # missing %end
    "%rep pkg/util.py ~no such anchor\nx\n%end\n",                                # anchor not found
    "%new pkg/util.py\n!nosuchmacro a|b\n%end\n",                                 # unknown macro
    "%new pkg/util.py\nok\n%end\ntrailing prose\n",                               # text outside a block
    "%nwe pkg/util.py\nx\n%end\n",                                           # typo of an op
    "%rep pkg/util.py 99\nx\n%end\n",                                             # line out of range
])
def test_claude_malformed_cf_is_denied_and_nothing_is_written(project, prog):
    before = (project / UTIL).read_text()
    inp = {"file_path": str(project / UTIL), "content": prog}
    code, out = run_hook("claude-pre", claude_payload(project, "Write", inp))
    assert code == 0                                           # hook script exits 0 even when blocking
    h = hso(out)
    assert h["permissionDecision"] == "deny" and "updatedInput" not in h
    assert "Nothing was written" in h["permissionDecisionReason"]
    assert (project / UTIL).read_text() == before


def test_claude_denied_raw_compact_text_never_reaches_a_file(project):
    """Even for a bad Edit the hook never answers with updatedInput carrying the raw program."""
    inp = {"file_path": str(project / UTIL), "old_string": "x", "new_string": "%rep pkg/util.py ~def old_name\nbroken"}
    code, out = run_hook("claude-pre", claude_payload(project, "Edit", inp))
    assert hso(out)["permissionDecision"] == "deny"
    assert "updatedInput" not in hso(out)


@pytest.mark.parametrize("fp,prog", [
    ("../outside.py", "%new ../outside.py\nx = 1\n%end\n"),
    ("pkg/ok.py", "%new ../outside.py\nx = 1\n%end\n"),
    ("pkg/ok.py", "%new /etc/passwd\nx\n%end\n"),
    ("/etc/hosts", "%new /etc/hosts\nx\n%end\n"),
    ("/etc/hosts", "%new hosts\nx\n%end\n"),
])
def test_claude_path_escape_is_denied(project, fp, prog):
    inp = {"file_path": fp if fp.startswith("/") else str(project / fp), "content": prog}
    code, out = run_hook("claude-pre", claude_payload(project, "Write", inp))
    assert code == 0 and hso(out)["permissionDecision"] == "deny"
    assert not (project.parent / "outside.py").exists()


def test_claude_symlink_escape_is_denied(project, tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    os.symlink(outside, project / "link")
    inp = {"file_path": str(project / "link/x.py"), "content": "%new link/x.py\nx = 1\n%end\n"}
    code, out = run_hook("claude-pre", claude_payload(project, "Write", inp))
    assert hso(out)["permissionDecision"] == "deny"
    assert list(outside.iterdir()) == []


def test_claude_write_program_must_target_its_own_file(project):
    inp = {"file_path": str(project / "pkg/a.py"), "content": "%new pkg/b.py\nx\n%end\n"}
    out = run_hook("claude-pre", claude_payload(project, "Write", inp))[1]
    assert hso(out)["permissionDecision"] == "deny" and "apply_compact" in hso(out)["permissionDecisionReason"]
    inp = {"file_path": str(project / "pkg/a.py"), "content": "%new pkg/a.py\nx\n%end\n%new pkg/b.py\ny\n%end\n"}
    out = run_hook("claude-pre", claude_payload(project, "Write", inp))[1]
    assert hso(out)["permissionDecision"] == "deny"
    inp = {"file_path": str(project / "README.md"), "content": "%rm README.md\n"}
    out = run_hook("claude-pre", claude_payload(project, "Write", inp))[1]
    assert hso(out)["permissionDecision"] == "deny"


def test_claude_unreadable_stdin_fails_open(project):
    # fail open: unreadable input must not block the edit (exit 0, no answer = call goes ahead unchanged)
    assert run_hook("claude-pre", "this is not json") == (0, None)
    assert run_hook("claude-pre", "[1, 2]") == (0, None)


def test_unknown_hook_name_is_a_usage_error():
    assert main(["nope"], io.StringIO("{}")) == 64
    assert main([], io.StringIO("{}")) == 64


# ------------------------------------------------------------------ Claude Code PostToolUse
def test_claude_post_returns_the_unified_diff_as_context(project):
    inp = {"file_path": str(project / UTIL), "content": REP}
    run_hook("claude-pre", claude_payload(project, "Write", inp, tool_use_id="toolu_AB"))
    post = claude_payload(project, "Write", inp, tool_use_id="toolu_AB", event="PostToolUse",
                          tool_response={"filePath": inp["file_path"], "type": "update"})
    code, out = run_hook("claude-post", post)
    h = hso(out)
    assert code == 0 and h["hookEventName"] == "PostToolUse"
    ctx = h["additionalContext"]
    assert "--- a/pkg/util.py" in ctx and "+def new_name(x):" in ctx and "-def old_name(x):" in ctx
    assert "updatedToolOutput" not in h        # object-shaped output: only safe field is additionalContext
    # consumed exactly once
    assert run_hook("claude-post", post) == (0, None)


def test_claude_post_replaces_a_string_tool_result(project):
    inp = {"file_path": str(project / UTIL), "content": REP}
    run_hook("claude-pre", claude_payload(project, "Write", inp, tool_use_id="toolu_S"))
    post = claude_payload(project, "Write", inp, tool_use_id="toolu_S", event="PostToolUse",
                          tool_response="File updated successfully.")
    h = hso(run_hook("claude-post", post)[1])
    assert h["updatedToolOutput"].startswith("File updated successfully.")
    assert "+def new_name(x):" in h["updatedToolOutput"]


def test_claude_post_is_silent_without_a_matching_pre(project):
    post = claude_payload(project, "Write", {"file_path": "x", "content": "y"}, tool_use_id="toolu_none",
                          event="PostToolUse", tool_response={"type": "create"})
    assert run_hook("claude-post", post) == (0, None)
    post["tool_name"] = "Bash"
    assert run_hook("claude-post", post) == (0, None)


def test_claude_non_cf_write_leaves_no_state_and_no_post_output(project):
    inp = {"file_path": str(project / "a.py"), "content": "print(1)\n"}
    assert run_hook("claude-pre", claude_payload(project, "Write", inp, tool_use_id="toolu_N")) == (0, None)
    post = claude_payload(project, "Write", inp, tool_use_id="toolu_N", event="PostToolUse", tool_response={})
    assert run_hook("claude-post", post) == (0, None)


# ------------------------------------------------------------------ Codex
def codex_payload(project, command, event="PreToolUse", **extra):
    return {"session_id": "s", "cwd": str(project), "hook_event_name": event, "model": "m", "turn_id": "t",
            "tool_name": "apply_patch", "tool_use_id": "call_1", "tool_input": {"command": command}, **extra}


def test_codex_compact_apply_patch_becomes_a_real_patch(project):
    prog = REP + "%new pkg/fresh.py\nFRESH = True\n%end\n%rm README.md\n"
    code, out = run_hook("codex-pre", codex_payload(project, prog))
    h = hso(out)
    assert code == 0 and h["permissionDecision"] == "allow"      # required alongside updatedInput
    patch = h["updatedInput"]["command"]
    assert isinstance(patch, str) and patch.startswith("*** Begin Patch\n")
    files = {p: (project / p).read_text() for p in (UTIL, "README.md")}
    got = apply_patch_text(patch, files)
    assert got["pkg/fresh.py"] == "FRESH = True\n" and "README.md" not in got
    assert got[UTIL].startswith("def new_name(x):\n")
    assert (project / "README.md").exists()                      # hook alone does not touch disk


def test_codex_normal_patch_passes_through(project):
    normal = "*** Begin Patch\n*** Add File: a.txt\n+hi\n*** End Patch\n"
    assert run_hook("codex-pre", codex_payload(project, normal)) == (0, None)
    p = codex_payload(project, "%new a.py\nx\n%end\n")
    p["tool_name"] = "Bash"
    assert run_hook("codex-pre", p) == (0, None)


def test_codex_malformed_or_unsafe_cf_is_denied(project):
    for prog in ("%rep pkg/util.py ~def old_name\nno end\n", "%new ../x.py\ny\n%end\n",
                 "%rep pkg/util.py ~nope\nx\n%end\n", "%rep pkg/util.py ~def helper(y)\ndef helper(y):\n%end\n"):
        code, out = run_hook("codex-pre", codex_payload(project, prog))
        h = hso(out)
        assert code == 0 and h["permissionDecision"] == "deny" and "updatedInput" not in h
    assert not (project.parent / "x.py").exists()


def test_codex_post_adds_the_diff_as_context(project):
    run_hook("codex-pre", codex_payload(project, REP))
    post = codex_payload(project, "ignored", event="PostToolUse", tool_response="Done!")
    out = run_hook("codex-post", post)[1]
    assert "+def new_name(x):" in hso(out)["additionalContext"]
    assert run_hook("codex-post", post) == (0, None)


# ------------------------------------------------------------------ real process, real stdin
def test_hook_as_a_subprocess(project, tmp_path):
    env = {**os.environ, "OUTPUT_COMPRESSION_STATE_DIR": str(tmp_path / "st")}
    payload = claude_payload(project, "Write", {"file_path": str(project / UTIL), "content": REP})
    r = subprocess.run([sys.executable, "-m", "output_compression.hooks", "claude-pre"], input=json.dumps(payload),
                       capture_output=True, text=True, env=env, timeout=30)
    assert r.returncode == 0 and r.stderr == ""
    assert json.loads(r.stdout)["hookSpecificOutput"]["updatedInput"]["content"].startswith("def new_name")
    plain = claude_payload(project, "Write", {"file_path": "a.py", "content": "x = 1\n"})
    r = subprocess.run([sys.executable, "-m", "output_compression.hooks", "claude-pre"], input=json.dumps(plain),
                       capture_output=True, text=True, env=env, timeout=30)
    assert (r.returncode, r.stdout, r.stderr) == (0, "", "")
    r = subprocess.run([sys.executable, "-m", "output_compression.hooks", "claude-pre"], input="garbage",
                       capture_output=True, text=True, env=env, timeout=30)
    assert r.returncode == 0 and r.stdout == "" and "letting the tool call go ahead" in r.stderr
