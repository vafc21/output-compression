import json
import re

import pytest

from output_compression import setup_config as sc

PY = "/fake/home/.local/share/output-compression/venv/bin/python"
STAMP = "20261127-120000"


def seed_settings(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    doc = {
        "model": "example-model",
        "permissions": {"allow": ["Bash(ls:*)"]},
        "env": {"FICTIONAL": "1"},
        "hooks": {
            "PreToolUse": [{"matcher": "Bash", "hooks": [{"type": "command", "command": "/usr/bin/true"}]}],
            "Stop": [{"hooks": [{"type": "command", "command": "echo done"}]}],
        },
    }
    path.write_text(json.dumps(doc, indent=4))
    return doc


def ours(doc):
    return [h for ev in doc.get("hooks", {}).values() for g in ev for h in g["hooks"] if sc.MARKER in h["command"]]


def test_install_merges_without_clobbering_and_backs_up(tmp_path):
    f = tmp_path / ".claude" / "settings.json"
    seed = seed_settings(f)
    msg = sc.hooks_install("claude", f, PY, stamp=STAMP)
    assert "backup: settings.json.bak-output-compression-20261127-120000" in msg
    assert (f.parent / f"settings.json.bak-output-compression-{STAMP}").read_text() == json.dumps(seed, indent=4)
    doc = json.loads(f.read_text())
    for k in ("model", "permissions", "env"):
        assert doc[k] == seed[k]
    assert doc["hooks"]["Stop"] == seed["hooks"]["Stop"]
    assert doc["hooks"]["PreToolUse"][0] == seed["hooks"]["PreToolUse"][0]
    pre, post = (g for g in (doc["hooks"]["PreToolUse"][1], doc["hooks"]["PostToolUse"][0]))
    assert pre["matcher"] == post["matcher"] == "Write|Edit"
    h = pre["hooks"][0]
    assert "onFailure" not in h and h["type"] == "command" and h["command"].startswith(f'"{PY}" -m output_compression.hooks claude-pre')
    assert "onFailure" not in post["hooks"][0]
    assert len(ours(doc)) == 2


def test_install_twice_is_idempotent_and_makes_no_second_backup(tmp_path):
    f = tmp_path / ".claude" / "settings.json"
    seed_settings(f)
    sc.hooks_install("claude", f, PY, stamp=STAMP)
    first = f.read_text()
    msg = sc.hooks_install("claude", f, PY, stamp="20261127-130000")
    assert msg.startswith("unchanged")
    assert f.read_text() == first and len(ours(json.loads(first))) == 2
    assert len(list(f.parent.glob("*.bak-output-compression-*"))) == 1


def test_reinstall_with_new_python_path_updates_in_place(tmp_path):
    f = tmp_path / "settings.json"
    sc.hooks_install("claude", f, PY, stamp=STAMP)
    sc.hooks_install("claude", f, "/other/python", stamp="20261127-130000")
    doc = json.loads(f.read_text())
    assert len(ours(doc)) == 2 and all("/other/python" in h["command"] for h in ours(doc))


def test_fail_open_no_onfailure_and_old_blocking_entry_is_replaced(tmp_path):
    """Fail open: never onFailure "block"; a re-install rewrites an entry from an older, blocking install."""
    f = tmp_path / "settings.json"
    old = {"type": "command", "command": f'"{PY}" -m output_compression.hooks claude-pre', "timeout": 30, "onFailure": "block"}
    f.write_text(json.dumps({"hooks": {"PreToolUse": [{"matcher": "Write|Edit", "hooks": [old]}]}}))
    assert sc.main(["hooks-install", "--kind", "claude", "--file", str(f), "--python", PY, "--no-on-failure",
                    "--stamp", STAMP]) == 0   # the old flag is still accepted (no-op)
    assert all("onFailure" not in h for h in ours(json.loads(f.read_text())))


def test_uninstall_removes_only_ours(tmp_path):
    f = tmp_path / ".claude" / "settings.json"
    seed = seed_settings(f)
    sc.hooks_install("claude", f, PY, stamp=STAMP)
    # the user edits the file afterwards: this must survive uninstall
    doc = json.loads(f.read_text())
    doc["model"] = "changed-later"
    doc["hooks"]["Stop"].append({"hooks": [{"type": "command", "command": "echo later"}]})
    f.write_text(json.dumps(doc))
    msg = sc.hooks_uninstall(f, stamp="20261127-140000")
    assert msg.startswith("updated")
    after = json.loads(f.read_text())
    assert ours(after) == [] and "PostToolUse" not in after["hooks"]
    assert after["model"] == "changed-later"
    assert after["hooks"]["PreToolUse"] == seed["hooks"]["PreToolUse"]
    assert after["hooks"]["Stop"][-1]["hooks"][0]["command"] == "echo later"
    assert after["permissions"] == seed["permissions"] and after["env"] == seed["env"]
    assert sc.hooks_uninstall(f).startswith("no output-compression hooks")


def test_uninstall_keeps_foreign_handlers_in_our_group(tmp_path):
    f = tmp_path / "settings.json"
    mine = sc.desired_hooks("claude", PY)["PreToolUse"][1]
    f.write_text(json.dumps({"hooks": {"PreToolUse": [{"matcher": "Write|Edit", "hooks": [
        {"type": "command", "command": "/their/lint"}, mine]}]}}))
    sc.hooks_uninstall(f, stamp=STAMP)
    assert json.loads(f.read_text())["hooks"]["PreToolUse"][0]["hooks"] == [{"type": "command", "command": "/their/lint"}]


def test_files_we_created_are_deleted_on_uninstall(tmp_path):
    f = tmp_path / ".codex" / "hooks.json"
    man = tmp_path / "data" / "manifest.json"
    msg = sc.hooks_install("codex", f, PY, stamp=STAMP, manifest=man)
    assert msg.startswith("created") and f.exists()
    doc = json.loads(f.read_text())
    assert doc["hooks"]["PreToolUse"][0]["matcher"] == "apply_patch"
    assert doc["hooks"]["PreToolUse"][0]["hooks"][0]["command"].endswith("codex-pre")
    assert sc.hooks_uninstall(f, manifest=man).startswith("deleted")
    assert not f.exists()


def test_preexisting_file_is_kept_after_uninstall(tmp_path):
    f = tmp_path / "hooks.json"
    f.write_text("{}")
    man = tmp_path / "manifest.json"
    sc.hooks_install("codex", f, PY, stamp=STAMP, manifest=man)
    sc.hooks_uninstall(f, stamp="20261127-150000", manifest=man)
    assert f.exists() and json.loads(f.read_text()) == {}


def test_invalid_json_or_shape_is_never_overwritten(tmp_path):
    f = tmp_path / "settings.json"
    f.write_text("{ not json")
    with pytest.raises(sc.ConfigError, match="not valid JSON"):
        sc.hooks_install("claude", f, PY, stamp=STAMP)
    assert f.read_text() == "{ not json"
    f.write_text(json.dumps({"hooks": []}))
    with pytest.raises(sc.ConfigError):
        sc.hooks_install("claude", f, PY, stamp=STAMP)
    f.write_text(json.dumps({"hooks": {"PreToolUse": {}}}))
    with pytest.raises(sc.ConfigError):
        sc.hooks_install("claude", f, PY, stamp=STAMP)


def test_dry_run_writes_nothing(tmp_path):
    f = tmp_path / ".claude" / "settings.json"
    assert sc.hooks_install("claude", f, PY, dry_run=True).startswith("would create")
    assert not f.parent.exists()
    seed_settings(f)
    before = f.read_text()
    assert sc.hooks_install("claude", f, PY, dry_run=True).startswith("would update")
    assert f.read_text() == before and len(list(f.parent.iterdir())) == 1


def test_duplicate_entries_from_an_older_run_are_collapsed(tmp_path):
    f = tmp_path / "settings.json"
    h = sc.desired_hooks("claude", PY)["PreToolUse"][1]
    f.write_text(json.dumps({"hooks": {"PreToolUse": [{"matcher": "Write|Edit", "hooks": [h]},
                                                       {"matcher": "Write|Edit", "hooks": [h]}]}}))
    sc.hooks_install("claude", f, PY, stamp=STAMP)
    doc = json.loads(f.read_text())
    assert len([x for x in ours(doc) if "claude-pre" in x["command"]]) == 1


def test_md_block_roundtrip(tmp_path):
    snip = tmp_path / "snip.md"
    snip.write_text("## Compact edits\nuse %rep\n")
    f = tmp_path / "CLAUDE.md"
    f.write_text("# My notes\n\nkeep this\n")
    sc.md_install(f, snip, stamp=STAMP)
    text = f.read_text()
    assert text.startswith("# My notes\n\nkeep this\n") and "use %rep" in text and sc.BLOCK_END in text
    assert sc.md_install(f, snip, stamp="20261127-160000").startswith("unchanged")
    snip.write_text("## Compact edits\nupdated text\n")
    sc.md_install(f, snip, stamp="20261127-170000")
    assert f.read_text().count(sc.BLOCK_END) == 1 and "updated text" in f.read_text() and "use %rep" not in f.read_text()
    sc.md_uninstall(f, stamp="20261127-180000")
    assert f.read_text() == "# My notes\n\nkeep this\n"
    assert sc.md_uninstall(f).startswith("no output-compression block")
    assert len(list(tmp_path.glob("CLAUDE.md.bak-output-compression-*"))) == 3


def test_md_file_we_created_is_removed(tmp_path):
    snip = tmp_path / "snip.md"
    snip.write_text("x\n")
    f = tmp_path / "sub" / "AGENTS.md"
    man = tmp_path / "m.json"
    sc.md_install(f, snip, stamp=STAMP, manifest=man)
    assert sc.md_uninstall(f, manifest=man).startswith("deleted") and not f.exists()


def test_md_unbalanced_marker_is_refused(tmp_path):
    f = tmp_path / "CLAUDE.md"
    f.write_text(sc.BLOCK_BEGIN + "\nhalf a block\n")
    snip = tmp_path / "s.md"
    snip.write_text("x\n")
    with pytest.raises(sc.ConfigError):
        sc.md_install(f, snip, stamp=STAMP)
    with pytest.raises(sc.ConfigError):
        sc.md_uninstall(f, stamp=STAMP)


def test_cli_entry_point_and_backup_name(tmp_path, capsys):
    f = tmp_path / "settings.json"
    f.write_text("{}")
    assert sc.main(["hooks-install", "--kind", "claude", "--file", str(f), "--python", PY, "--stamp", STAMP]) == 0
    assert re.search(r"backup: settings\.json\.bak-output-compression-\d{8}-\d{6}", capsys.readouterr().out)
    f.write_text("nope")
    assert sc.main(["hooks-install", "--kind", "claude", "--file", str(f), "--python", PY]) == 2
    m = tmp_path / "m.json"
    assert sc.main(["manifest-set", "--manifest", str(m), "--key", "mcp_claude", "--value", "1"]) == 0
    capsys.readouterr()
    assert sc.main(["manifest-get", "--manifest", str(m), "--key", "mcp_claude"]) == 0
    assert capsys.readouterr().out.strip() == "1"
