import os

import pytest

from output_compression.apply import ApplyError, Workspace


def test_symlink_alias_of_one_file_is_rejected(project):
    os.symlink(project / "pkg/util.py", project / "pkg/link.py")
    prog = "%rep pkg/util.py ~def helper(y)\nA\n%end\n%rep pkg/link.py ~def tail()\nB\n%end\n"
    before = (project / "pkg/util.py").read_text()
    with pytest.raises(ApplyError, match="same file"):
        Workspace(project).apply_program(prog)
    assert (project / "pkg/util.py").read_text() == before


@pytest.mark.parametrize("name", [".gitmodules", ".gitattributes", ".github/x.yml", ".vscode/tasks.json", ".husky/pre-commit",
                                  ".npmrc", ".netrc", ".devcontainer/devcontainer.json"])
def test_more_protected_names(project, name):
    with pytest.raises(ApplyError, match="refusing"):
        Workspace(project).apply_program(f"%new {name}\nx\n%end\n")


def test_home_and_root_are_not_workspaces(tmp_path, monkeypatch):
    home = tmp_path / "h"; home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    with pytest.raises(ApplyError, match="project directory"):
        Workspace(home)
    with pytest.raises(ApplyError, match="project directory"):
        Workspace("/")
    (home / "proj").mkdir()
    Workspace(home / "proj")   # a folder inside home is fine
