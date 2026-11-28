"""Health check for an installed output-compression ("./install.sh --check").

Runs on the system python straight from the repo (so it still works when the private venv is broken) and
drives the venv python in subprocesses. Checks:
  1. the private venv python exists and imports the package,
  2. the hook entries are present in the configured Claude Code / Codex config files (and point at that python),
  3. the instruction snippets are present,
  4. a tiny compact program really expands, in a temporary folder (never the user's project), through the
     installed hook command: CF is expanded, a normal edit passes through untouched, a broken program is refused.
Exit 0 when everything is fine, 1 otherwise, with a plain-English fix for each problem.

  python -m output_compression.doctor --python VPY --manifest M
      [--claude-settings F --claude-md F] [--codex-hooks F --codex-md F]
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

MARKER = "output_compression.hooks"
BEGIN = "<!-- output-compression:begin"
REINSTALL = "run ./install.sh again (it repairs the install and keeps your settings)"


class Report:
    def __init__(self, color: bool):
        self.problems: list = []
        self.color = color

    def _c(self, code, text):
        return f"\033[{code}m{text}\033[0m" if self.color else text

    def ok(self, msg):
        print(f"  {self._c('32', '✓')} {msg}")

    def bad(self, msg, fix):
        print(f"  {self._c('31', '✗')} {msg}")
        self.problems.append((msg, fix))

    def note(self, msg):
        print(f"  {self._c('2', '-')} {msg}")


def _manifest(path) -> dict:
    try:
        d = json.loads(Path(path).read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError, TypeError):
        return {}


def _our_handlers(path: Path):
    """[(event, matcher, handler)] of our entries, or None if the file is missing / unreadable."""
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    out = []
    hooks = doc.get("hooks") if isinstance(doc, dict) else None
    if not isinstance(hooks, dict):
        return out
    for event, groups in hooks.items():
        for g in groups if isinstance(groups, list) else []:
            if not isinstance(g, dict) or not isinstance(g.get("hooks"), list):
                continue
            for h in g["hooks"]:
                if isinstance(h, dict) and MARKER in str(h.get("command", "")):
                    out.append((event, g.get("matcher"), h))
    return out


def _has_block(path: Path) -> bool:
    try:
        return any(line.startswith(BEGIN) for line in path.read_text(encoding="utf-8").splitlines())
    except (OSError, UnicodeDecodeError):
        return False


def check_hooks(r: Report, label: str, path: Path, python: str, names: dict, matcher: str) -> None:
    found = _our_handlers(path)
    if found is None:
        r.bad(f"{label}: cannot read {path}", f"{REINSTALL}; if the file is broken, restore it from a "
              f"{path.name}.bak-output-compression-* backup next to it")
        return
    for event, name in names.items():
        mine = [(m, h) for ev, m, h in found if ev == event and f"{MARKER} {name}" in h.get("command", "")]
        if not mine:
            r.bad(f"{label}: the {event} hook is missing from {path}", REINSTALL)
            continue
        m, h = mine[0]
        if python not in h.get("command", ""):
            r.bad(f"{label}: the {event} hook points at a different Python than this install", REINSTALL)
        elif m != matcher:
            r.bad(f"{label}: the {event} hook matches {m!r} instead of {matcher!r}", REINSTALL)
        elif h.get("onFailure") == "block":
            r.bad(f"{label}: the {event} hook still uses the old blocking setting (onFailure \"block\"), "
                  "which would stop all edits if the hook ever broke", REINSTALL)
        else:
            r.ok(f"{label}: {event} hook is set up")


def _run(cmd, payload=None, env=None, timeout=60):
    return subprocess.run(cmd, input=None if payload is None else json.dumps(payload), capture_output=True,
                          text=True, env=env, timeout=timeout)


def smoke_test(r: Report, python: str, kinds: list) -> None:
    """Expand a tiny program through the installed hook command, in a throwaway folder."""
    with tempfile.TemporaryDirectory(prefix="oc-check-") as tmp:
        proj = Path(tmp) / "project"
        (proj / "pkg").mkdir(parents=True)
        target = proj / "pkg" / "util.py"
        target.write_text("def old_name(x):\n    return x\n", encoding="utf-8")
        env = {**os.environ, "OUTPUT_COMPRESSION_STATE_DIR": str(Path(tmp) / "state")}
        env.pop("PYTHONPATH", None)   # test the venv on its own, not the repo checkout
        prog = "%rep pkg/util.py ~def old_name\ndef new_name(x):\n%end\n"
        want = "def new_name(x):\n    return x\n"
        try:
            # the library itself, applied to the temp copy only
            code = ("import sys; from output_compression import Workspace; "
                    "Workspace(sys.argv[1]).apply_program(sys.stdin.read())")
            p = subprocess.run([python, "-c", code, str(proj)], input=prog, capture_output=True, text=True,
                               env=env, timeout=60)
            if p.returncode != 0 or target.read_text(encoding="utf-8") != want:
                r.bad("test edit: applying a tiny compact program in a temp folder did not work", REINSTALL)
                return
            r.ok("test edit: a tiny compact program was applied correctly (in a temp folder)")
            target.write_text("def old_name(x):\n    return x\n", encoding="utf-8")
            hook = [python, "-m", MARKER]
            if "claude" in kinds:
                cf = {"cwd": str(proj), "tool_name": "Write", "tool_use_id": "oc_check_1",
                      "tool_input": {"file_path": str(target), "content": prog}}
                out = _run(hook + ["claude-pre"], cf, env)
                got = json.loads(out.stdout or "{}").get("hookSpecificOutput", {}).get("updatedInput", {})
                plain = {**cf, "tool_input": {"file_path": str(proj / "b.py"), "content": "x = 1\n"}}
                p2 = _run(hook + ["claude-pre"], plain, env)
                bad = {**cf, "tool_input": {"file_path": str(target), "content": "%rep pkg/util.py ~no_such_line\nx\n%end\n"}}
                p3 = _run(hook + ["claude-pre"], bad, env)
                deny = json.loads(p3.stdout or "{}").get("hookSpecificOutput", {}).get("permissionDecision")
                if out.returncode != 0 or got.get("content") != want:
                    r.bad("Claude Code hook: did not expand a compact program", REINSTALL)
                elif p2.returncode != 0 or p2.stdout.strip():
                    r.bad("Claude Code hook: changed a normal edit (it should leave it alone)", REINSTALL)
                elif deny != "deny":
                    r.bad("Claude Code hook: did not refuse a broken compact program", REINSTALL)
                else:
                    r.ok("Claude Code hook: expands compact edits, leaves normal edits alone, refuses broken ones")
            if "codex" in kinds:
                cf = {"cwd": str(proj), "tool_name": "apply_patch", "tool_use_id": "oc_check_2",
                      "tool_input": {"command": prog}}
                out = _run(hook + ["codex-pre"], cf, env)
                cmd = json.loads(out.stdout or "{}").get("hookSpecificOutput", {}).get("updatedInput", {}).get("command", "")
                normal = {**cf, "tool_input": {"command": "*** Begin Patch\n*** End Patch\n"}}
                p2 = _run(hook + ["codex-pre"], normal, env)
                if out.returncode != 0 or not cmd.startswith("*** Begin Patch") or "+def new_name(x):" not in cmd:
                    r.bad("Codex hook: did not turn a compact program into a patch", REINSTALL)
                elif p2.returncode != 0 or p2.stdout.strip():
                    r.bad("Codex hook: changed a normal patch (it should leave it alone)", REINSTALL)
                else:
                    r.ok("Codex hook: turns compact edits into normal patches, leaves normal patches alone")
        except (OSError, ValueError, subprocess.SubprocessError) as e:
            r.bad(f"test edit: could not run the installed Python ({type(e).__name__}: {e})", REINSTALL)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="output_compression.doctor")
    ap.add_argument("--python", required=True)
    ap.add_argument("--manifest", required=True)
    ap.add_argument("--claude-settings")
    ap.add_argument("--claude-md")
    ap.add_argument("--codex-hooks")
    ap.add_argument("--codex-md")
    a = ap.parse_args(argv)
    try:
        sys.stdout.reconfigure(errors="replace")   # a non-UTF-8 terminal gets '?' instead of a crash
    except (AttributeError, ValueError):
        pass
    color = os.environ.get("OC_COLOR") == "1"
    r = Report(color)
    m = _manifest(a.manifest)

    # 1. private python
    if not Path(a.python).exists():
        r.bad(f"the private Python is missing ({a.python})",
              "run ./install.sh (if you never installed, this is expected)")
    else:
        try:
            p = subprocess.run([a.python, "-c", "import output_compression as o; print(o.__version__)"],
                               capture_output=True, text=True, timeout=60,
                               env={k: v for k, v in os.environ.items() if k != "PYTHONPATH"})
            if p.returncode == 0:
                r.ok(f"private Python works (output-compression {p.stdout.strip()})")
            else:
                r.bad("the private Python cannot load output-compression (often after a system Python upgrade)",
                      REINSTALL)
        except (OSError, subprocess.SubprocessError) as e:
            r.bad(f"the private Python does not start ({e})", REINSTALL)

    # 2 + 3. which tools were set up: the manifest says so; older installs are recognised by their hook entries
    kinds = []
    for kind, hooks_file, md_file, names, matcher, label in (
            ("claude", a.claude_settings, a.claude_md, {"PreToolUse": "claude-pre", "PostToolUse": "claude-post"}, "Write|Edit", "Claude Code"),
            ("codex", a.codex_hooks, a.codex_md, {"PreToolUse": "codex-pre", "PostToolUse": "codex-post"}, "apply_patch", "Codex")):
        if not hooks_file:
            continue
        flag = m.get(f"configured_{kind}")
        present = bool(_our_handlers(Path(hooks_file)))
        if flag != "1" and not present:
            r.note(f"{label}: not set up (that is fine if you don't use it)")
            continue
        kinds.append(kind)
        check_hooks(r, label, Path(hooks_file), a.python, names, matcher)
        if md_file:
            if _has_block(Path(md_file)):
                r.ok(f"{label}: instructions for the AI are in {md_file}")
            else:
                r.bad(f"{label}: the instructions for the AI are missing from {md_file}", REINSTALL)

    # 4. real expansion, in a temp folder
    if Path(a.python).exists():
        smoke_test(r, a.python, kinds)

    print()
    if not r.problems:
        print(r._c("32;1", "Everything looks good.") + (" Hooks are set up for: " + ", ".join(
            {"claude": "Claude Code", "codex": "Codex"}[k] for k in kinds) + "." if kinds else
            " No Claude Code or Codex hooks are set up yet; install one of them, then run ./install.sh again."))
        return 0
    print(r._c("31;1", f"Found {len(r.problems)} problem(s). How to fix:"))
    for i, (msg, fix) in enumerate(r.problems, 1):
        print(f"  {i}. {msg}\n     -> {fix}")
    print("  Edits keep working meanwhile: if the hook is broken, Claude Code / Codex just make normal edits.")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
