import os

import pytest

from output_compression.apply import (
    ApplyError,
    CFError,
    Workspace,
    edit_pair,
    looks_like_cf,
    result_to_unified_diff,
    to_apply_patch,
    unified_diff,
)
from output_compression.decoder import decode
from support import apply_patch_text

REP = "%rep pkg/util.py ~def old_name\ndef new_name(x):\n%end\n"


def read(root, rel):
    return (root / rel).read_text(encoding="utf-8")


def test_looks_like_cf():
    assert looks_like_cf("%new a.py\nx = 1\n%end\n")
    assert looks_like_cf("\n\n%rep a.py 3\n%end\n")
    assert looks_like_cf("%rm a.py")
    assert not looks_like_cf("import os\n%new a.py\n")
    assert not looks_like_cf("%matplotlib inline\n")
    assert not looks_like_cf("%newline is not an op\n")
    assert not looks_like_cf("*** Begin Patch\n*** End Patch\n")
    assert looks_like_cf("%nwe a.py\nx\n%end\n")        # typo of an op: must be answered with an error
    assert looks_like_cf("%end\n")
    assert not looks_like_cf("%run script.py\n")
    assert not looks_like_cf("%%time\n")
    assert not looks_like_cf("")
    assert not looks_like_cf("   \n  \n")


def test_plan_does_not_write_and_apply_does(project):
    ws = Workspace(project)
    plan = ws.plan(REP)
    assert "old_name" in read(project, "pkg/util.py")      # plan alone writes nothing
    ws.apply(plan)
    assert "def new_name(x):" in read(project, "pkg/util.py")
    assert "old_name" not in read(project, "pkg/util.py")


def test_new_file_creates_directories(project):
    ws = Workspace(project)
    ws.apply_program("%new deep/er/mod.py\nX = 1\n%end\n")
    assert read(project, "deep/er/mod.py") == "X = 1\n"


def test_multi_file_program_with_delete(project):
    ws = Workspace(project)
    prog = REP + "%new pkg/new.py\nA = 1\n%end\n%rm README.md\n"
    plan = ws.apply_program(prog)
    assert sorted((c.kind, c.path) for c in plan.changed) == [
        ("created", "pkg/new.py"), ("deleted", "README.md"), ("modified", "pkg/util.py")]
    assert not (project / "README.md").exists()
    assert (project / "pkg/new.py").exists()


def test_bad_program_writes_nothing(project):
    ws = Workspace(project)
    before = read(project, "pkg/util.py")
    with pytest.raises(CFError):
        ws.apply_program(REP + "%new pkg/z.py\nx\n")          # missing %end
    with pytest.raises(CFError):
        ws.apply_program(REP + "%rep pkg/util.py ~nonexistent anchor\nx\n%end\n")
    assert read(project, "pkg/util.py") == before
    assert not (project / "pkg/z.py").exists()


@pytest.mark.parametrize("prog", [
    "%new ../escape.py\nx = 1\n%end\n",
    "%new /tmp/escape.py\nx = 1\n%end\n",
    "%new a/../../escape.py\nx = 1\n%end\n",
    "%rm ../x\n",
    "%rep ../pkg/util.py 1\nx\n%end\n",
    "%new pkg\\\\win.py\nx\n%end\n",
])
def test_lexical_path_escape_is_rejected(project, prog):
    ws = Workspace(project)
    with pytest.raises((CFError, ApplyError)):
        ws.apply_program(prog)
    assert not (project.parent / "escape.py").exists()


def test_symlinked_directory_escape_is_rejected(project, tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    os.symlink(outside, project / "link")
    with pytest.raises(ApplyError, match="escapes"):
        Workspace(project).apply_program("%new link/evil.py\nx = 1\n%end\n")
    assert list(outside.iterdir()) == []


def test_symlinked_file_escape_is_rejected(project, tmp_path):
    secret = tmp_path / "secret.txt"
    secret.write_text("top\nsecret\n")
    os.symlink(secret, project / "peek.txt")
    ws = Workspace(project)
    with pytest.raises(ApplyError, match="escapes"):
        ws.apply_program("%rep peek.txt 1\nchanged\n%end\n")
    with pytest.raises(ApplyError, match="escapes"):
        ws.apply_program("%new pkg/copy.py\n%cp peek.txt 1-2\n%end\n")   # cannot read it either
    assert secret.read_text() == "top\nsecret\n"


def test_absolute_resolve_outside_root_rejected(project, tmp_path):
    ws = Workspace(project)
    with pytest.raises(ApplyError):
        ws.resolve(tmp_path / "other.py")
    assert ws.resolve(project / "pkg/util.py") == (project / "pkg/util.py").resolve()


def test_dot_git_is_refused(project):
    (project / ".git").mkdir()
    with pytest.raises(ApplyError, match=r"\.git"):
        Workspace(project).apply_program("%new .git/hooks/pre-commit\nrm -rf /\n%end\n")


def test_non_utf8_file_is_refused(project):
    (project / "blob.bin").write_bytes(b"\xff\xfe\x00bin")
    with pytest.raises(ApplyError, match="UTF-8"):
        Workspace(project).apply_program("%rep blob.bin 1\nx\n%end\n")


def test_apply_rolls_back_on_failure(project, monkeypatch):
    ws = Workspace(project)
    before = read(project, "pkg/util.py")
    plan = ws.plan(REP + "%new pkg/second.py\nB = 2\n%end\n")
    real_replace = os.replace
    calls = {"n": 0}

    def flaky(src, dst):
        calls["n"] += 1
        if calls["n"] == 2:
            raise OSError("disk went away")
        return real_replace(src, dst)

    monkeypatch.setattr(os, "replace", flaky)
    with pytest.raises(ApplyError, match="rolled back"):
        ws.apply(plan)
    monkeypatch.undo()
    assert read(project, "pkg/util.py") == before
    assert not (project / "pkg/second.py").exists()
    assert not [p for p in project.rglob(".oc-*")]


def test_crlf_files_stay_crlf(project):
    (project / "win.txt").write_bytes(b"one\r\ntwo\r\nthree\r\n")
    ws = Workspace(project)
    ws.apply_program("%rep win.txt ~two\nTWO\n%end\n")
    assert (project / "win.txt").read_bytes() == b"one\r\nTWO\r\nthree\r\n"


def test_unified_diff_shapes(project):
    ws = Workspace(project)
    plan = ws.plan(REP + "%new pkg/new.py\nA = 1\n%end\n%rm README.md\n")
    d = unified_diff(plan)
    assert "--- a/pkg/util.py\n+++ b/pkg/util.py" in d
    assert "-def old_name(x):\n+def new_name(x):" in d
    assert "--- /dev/null\n+++ b/pkg/new.py" in d
    assert "+A = 1" in d
    assert "--- a/README.md\n+++ /dev/null" in d


def test_unified_diff_truncates(project):
    ws = Workspace(project)
    body = "".join(f"line {i}\n" for i in range(500))
    plan = ws.plan(f"%new big.txt\n{body}%end\n")
    d = unified_diff(plan, max_chars=500)
    assert len(d) < 700 and "diff truncated" in d


def test_result_to_unified_diff_without_filesystem():
    orig = {"a.py": "x = 1\ny = 2\n"}
    res = decode("%rep a.py ~y = 2\ny = 3\n%end\n%new b.py\nz = 1\n%end\n", orig)
    d = result_to_unified_diff(orig, res)
    assert "-y = 2\n+y = 3" in d and "+++ b/b.py" in d


def test_no_change_gives_empty_diff(project):
    ws = Workspace(project)
    plan = ws.plan("%rep pkg/util.py ~def helper(y)\ndef helper(y):\n%end\n")
    assert plan.changed == [] and unified_diff(plan) == ""


def test_apply_patch_roundtrip_matches_decoder(project):
    ws = Workspace(project)
    prog = (
        "%rep pkg/util.py ~def old_name\ndef new_name(x):\n%end\n"
        "%ins pkg/util.py after ~return y * 2\n\n\ndef added(z):\n    return z - 1\n%end\n"
        "%del pkg/util.py ~def tail() ~~ return None\n"
        "%new pkg/fresh.py\nFRESH = True\n%end\n%rm README.md\n"
    )
    plan = ws.plan(prog)
    patch = to_apply_patch(plan)
    assert patch.startswith("*** Begin Patch\n") and patch.endswith("*** End Patch\n")
    files = {p: read(project, p) for p in ("pkg/util.py", "README.md")}
    expected = {c.path: c.new for c in plan.changed if c.new is not None}
    got = apply_patch_text(patch, files)
    assert "README.md" not in got
    for path, text in expected.items():
        assert got[path] == text, path


def test_edit_pair_unique_and_exact():
    old = "a = 1\nb = 2\nb = 2\nc = 3\n"
    new = "a = 1\nb = 2\nb = 9\nc = 3\n"
    o, n = edit_pair(old, new)
    assert old.count(o) == 1 and old.replace(o, n) == new
    with pytest.raises(ApplyError):
        edit_pair(old, old)


def test_edit_pair_pure_insertion_and_deletion():
    old = "x\ny\nz\n"
    o, n = edit_pair(old, "x\ny\nNEW\nz\n")
    assert old.replace(o, n) == "x\ny\nNEW\nz\n"
    o, n = edit_pair(old, "x\nz\n")
    assert old.replace(o, n) == "x\nz\n"
