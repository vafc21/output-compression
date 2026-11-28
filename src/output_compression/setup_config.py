"""Config-file editing used by install.sh (kept in Python so it can be unit-tested).

Everything here is marker based. Our hook handlers are recognised by the text
"output_compression.hooks" in their command; our instruction snippets live between
<!-- output-compression:begin --> and <!-- output-compression:end --> lines. Anything else in a
config file is left exactly as the user wrote it (values and keys; JSON whitespace is normalised).

CLI (used by install.sh):
  python -m output_compression.setup_config hooks-install   --kind claude|codex --file F --python PY
  python -m output_compression.setup_config hooks-uninstall --file F
  python -m output_compression.setup_config md-install     --file F --snippet S
  python -m output_compression.setup_config md-uninstall   --file F
  common flags: --dry-run  --stamp YYYYMMDD-HHMMSS  --manifest PATH
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import time
from pathlib import Path

MARKER = "output_compression.hooks"
BLOCK_BEGIN = "<!-- output-compression:begin (managed by install.sh; ./install.sh --uninstall removes it) -->"
BLOCK_END = "<!-- output-compression:end -->"
_BEGIN_PREFIX = "<!-- output-compression:begin"


class ConfigError(Exception):
    pass


# ---- hook definitions -------------------------------------------------------------------

def _q(path: str) -> str:
    return '"' + path.replace("\\", "\\\\").replace('"', '\\"') + '"'


def hook_command(python: str, name: str) -> str:
    return f"{_q(python)} -m {MARKER} {name}"


def desired_hooks(kind: str, python: str) -> dict:
    """{event: (matcher, handler)} for one CLI.

    Fail-open on purpose: no onFailure "block". If the hook cannot start (missing venv python) or times out,
    the edit goes ahead unchanged instead of every Write/Edit being blocked. A re-install replaces an older
    entry that still had onFailure "block".
    """
    if kind == "claude":
        pre = {"type": "command", "command": hook_command(python, "claude-pre"), "timeout": 30}
        post = {"type": "command", "command": hook_command(python, "claude-post"), "timeout": 30}
        return {"PreToolUse": ("Write|Edit", pre), "PostToolUse": ("Write|Edit", post)}
    if kind == "codex":
        pre = {"type": "command", "command": hook_command(python, "codex-pre"), "timeout": 30,
               "statusMessage": "Expanding compact edit"}
        post = {"type": "command", "command": hook_command(python, "codex-post"), "timeout": 30}
        return {"PreToolUse": ("apply_patch", pre), "PostToolUse": ("apply_patch", post)}
    raise ConfigError(f"unknown kind {kind!r}")


def _is_ours(handler) -> bool:
    return isinstance(handler, dict) and MARKER in str(handler.get("command", ""))


def _hooks_table(doc: dict, create: bool) -> dict:
    hooks = doc.get("hooks")
    if hooks is None:
        if not create:
            return {}
        hooks = doc["hooks"] = {}
    if not isinstance(hooks, dict):
        raise ConfigError('"hooks" is not an object; refusing to edit this file')
    return hooks


def merge_hooks(doc: dict, desired: dict) -> bool:
    """Add (or update in place) our handlers. Returns True if doc changed. Never touches other handlers."""
    changed = False
    hooks = _hooks_table(doc, create=True)
    for event, (matcher, handler) in desired.items():
        groups = hooks.setdefault(event, [])
        if not isinstance(groups, list):
            raise ConfigError(f'"hooks.{event}" is not a list; refusing to edit this file')
        found = [(gi, hi) for gi, g in enumerate(groups) if isinstance(g, dict) and isinstance(g.get("hooks"), list)
                 for hi, h in enumerate(g["hooks"]) if _is_ours(h)]
        if not found:
            groups.append({"matcher": matcher, "hooks": [handler]})
            changed = True
            continue
        gi, hi = found[0]
        if groups[gi]["hooks"][hi] != handler:
            groups[gi]["hooks"][hi] = handler
            changed = True
        if groups[gi].get("matcher") != matcher and len(groups[gi]["hooks"]) == 1:
            groups[gi]["matcher"] = matcher
            changed = True
        for gj, hj in reversed(found[1:]):   # duplicates from older runs
            del groups[gj]["hooks"][hj]
            changed = True
        _prune(groups)
    return changed


def _prune(groups: list) -> None:
    groups[:] = [g for g in groups if not (isinstance(g, dict) and g.get("hooks") == [] and "matcher" in g)]


def remove_hooks(doc: dict) -> bool:
    """Remove only our handlers (and groups/events/'hooks' that this leaves empty)."""
    hooks = _hooks_table(doc, create=False)
    changed = False
    for event in list(hooks):
        groups = hooks[event]
        if not isinstance(groups, list):
            continue
        ev_changed = False
        for g in groups:
            if isinstance(g, dict) and isinstance(g.get("hooks"), list):
                keep = [h for h in g["hooks"] if not _is_ours(h)]
                if len(keep) != len(g["hooks"]):
                    g["hooks"] = keep
                    ev_changed = True
        if ev_changed:
            _prune(groups)
            changed = True
            if groups == []:
                del hooks[event]
    if changed and not hooks:
        del doc["hooks"]
    return changed


# ---- instruction-file blocks ----------------------------------------------------------------

def upsert_block(text: str, snippet: str) -> str:
    block = f"{BLOCK_BEGIN}\n{snippet.strip()}\n{BLOCK_END}\n"
    lines = text.splitlines(keepends=True)
    b = next((i for i, l in enumerate(lines) if l.startswith(_BEGIN_PREFIX)), None)
    if b is not None:
        e = next((i for i in range(b, len(lines)) if lines[i].strip() == BLOCK_END), None)
        if e is None:
            raise ConfigError("found a begin marker without an end marker; fix the file by hand")
        return "".join(lines[:b]) + block + "".join(lines[e + 1:])
    if text and not text.endswith("\n"):
        text += "\n"
    if text.strip():
        text += "\n"
    return text + block


def strip_block(text: str) -> str:
    lines = text.splitlines(keepends=True)
    b = next((i for i, l in enumerate(lines) if l.startswith(_BEGIN_PREFIX)), None)
    if b is None:
        return text
    e = next((i for i in range(b, len(lines)) if lines[i].strip() == BLOCK_END), None)
    if e is None:
        raise ConfigError("found a begin marker without an end marker; fix the file by hand")
    head, tail = lines[:b], lines[e + 1:]
    if head and head[-1].strip() == "" and (not tail or tail[0].strip() == ""):
        head.pop()   # the blank separator we added
    return "".join(head) + "".join(tail)


# ---- files, backups, manifest -----------------------------------------------------------------

def stamp_now() -> str:
    return time.strftime("%Y%m%d-%H%M%S")


def _backup(path: Path, stamp: str) -> Path:
    dest = path.with_name(f"{path.name}.bak-output-compression-{stamp}")
    n = 0
    while dest.exists():
        n += 1
        dest = path.with_name(f"{path.name}.bak-output-compression-{stamp}.{n}")
    shutil.copy2(path, dest)
    return dest


def _manifest_load(path) -> dict:
    if not path:
        return {}
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _manifest_save(path, data: dict) -> None:
    if not path:
        return
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")


def _created_list(m: dict) -> list:
    return m.setdefault("created_files", [])


def write_text(path: Path, text: str, stamp: str, dry_run: bool, manifest) -> str:
    """Write with a timestamped backup of any existing file. Returns a human-readable action."""
    if path.is_symlink():          # keep dotfiles-repo symlinks intact: edit the target, not the link
        path = Path(os.path.realpath(path))
    existed = path.exists()
    if existed and path.read_text(encoding="utf-8") == text:
        return f"unchanged: {path}"
    if dry_run:
        return f"would {'update' if existed else 'create'}: {path}" + (" (backup first)" if existed else "")
    msg = ""
    if existed:
        msg = f" (backup: {_backup(path, stamp).name})"
    else:
        path.parent.mkdir(parents=True, exist_ok=True)
        m = _manifest_load(manifest)
        if str(path) not in _created_list(m):
            _created_list(m).append(str(path))
        _manifest_save(manifest, m)
    tmp = path.with_name(path.name + ".oc-tmp")
    tmp.write_text(text, encoding="utf-8")
    if existed:
        shutil.copymode(path, tmp)
    os.replace(tmp, path)
    return f"{'updated' if existed else 'created'}: {path}{msg}"


def _remove_file(path: Path, dry_run: bool, manifest) -> str:
    if dry_run:
        return f"would delete (we created it, nothing else is in it): {path}"
    path.unlink()
    m = _manifest_load(manifest)
    if str(path) in _created_list(m):
        _created_list(m).remove(str(path))
        _manifest_save(manifest, m)
    return f"deleted (we created it, nothing else was in it): {path}"


def _was_created(path: Path, manifest) -> bool:
    return str(path) in _manifest_load(manifest).get("created_files", [])


def _load_json(path: Path) -> dict:
    if not path.exists():
        return {}
    raw = path.read_text(encoding="utf-8")
    if not raw.strip():
        return {}
    try:
        doc = json.loads(raw)
    except ValueError as e:
        backups = sorted(path.parent.glob(path.name + ".bak-output-compression-*"))
        hint = f" (latest backup we made: {backups[-1]})" if backups else ""
        raise ConfigError(f"{path} is not valid JSON ({e}); not touching it{hint}") from None
    if not isinstance(doc, dict):
        raise ConfigError(f"{path} is not a JSON object; not touching it")
    return doc


def _dump(doc: dict) -> str:
    return json.dumps(doc, indent=2, ensure_ascii=False) + "\n"


# ---- commands --------------------------------------------------------------------------------

def hooks_install(kind, file, python, dry_run=False, stamp=None, manifest=None) -> str:
    path = Path(file)
    doc = _load_json(path)
    merge_hooks(doc, desired_hooks(kind, python))
    return write_text(path, _dump(doc), stamp or stamp_now(), dry_run, manifest)


def hooks_uninstall(file, dry_run=False, stamp=None, manifest=None) -> str:
    path = Path(file)
    if not path.exists():
        return f"nothing to do (missing): {path}"
    doc = _load_json(path)
    if not remove_hooks(doc):
        return f"no output-compression hooks in: {path}"
    if not doc and _was_created(path, manifest):
        return _remove_file(path, dry_run, manifest)
    return write_text(path, _dump(doc), stamp or stamp_now(), dry_run, manifest)


def md_install(file, snippet_file, dry_run=False, stamp=None, manifest=None) -> str:
    path = Path(file)
    text = path.read_text(encoding="utf-8") if path.exists() else ""
    new = upsert_block(text, Path(snippet_file).read_text(encoding="utf-8"))
    return write_text(path, new, stamp or stamp_now(), dry_run, manifest)


def md_uninstall(file, dry_run=False, stamp=None, manifest=None) -> str:
    path = Path(file)
    if not path.exists():
        return f"nothing to do (missing): {path}"
    text = path.read_text(encoding="utf-8")
    new = strip_block(text)
    if new == text:
        return f"no output-compression block in: {path}"
    if not new.strip() and _was_created(path, manifest):
        return _remove_file(path, dry_run, manifest)
    return write_text(path, new, stamp or stamp_now(), dry_run, manifest)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="output_compression.setup_config")
    sub = ap.add_subparsers(dest="cmd", required=True)

    def common(p):
        p.add_argument("--file", required=True)
        p.add_argument("--dry-run", action="store_true")
        p.add_argument("--stamp")
        p.add_argument("--manifest")

    p = sub.add_parser("hooks-install")
    common(p)
    p.add_argument("--kind", required=True, choices=["claude", "codex"])
    p.add_argument("--python", required=True)
    p.add_argument("--no-on-failure", action="store_true", help=argparse.SUPPRESS)   # no-op, kept for old callers
    p = sub.add_parser("hooks-uninstall")
    common(p)
    p = sub.add_parser("md-install")
    common(p)
    p.add_argument("--snippet", required=True)
    p = sub.add_parser("md-uninstall")
    common(p)
    for name in ("manifest-set", "manifest-get"):
        p = sub.add_parser(name)
        p.add_argument("--manifest", required=True)
        p.add_argument("--key", required=True)
        if name == "manifest-set":
            p.add_argument("--value", required=True)
    a = ap.parse_args(argv)
    try:
        if a.cmd == "manifest-set":
            m = _manifest_load(a.manifest)
            m[a.key] = a.value
            _manifest_save(a.manifest, m)
            print(f"{a.key}={a.value}")
            return 0
        if a.cmd == "manifest-get":
            print(_manifest_load(a.manifest).get(a.key, ""))
            return 0
        if a.cmd == "hooks-install":
            msg = hooks_install(a.kind, a.file, a.python, a.dry_run, a.stamp, a.manifest)
        elif a.cmd == "hooks-uninstall":
            msg = hooks_uninstall(a.file, a.dry_run, a.stamp, a.manifest)
        elif a.cmd == "md-install":
            msg = md_install(a.file, a.snippet, a.dry_run, a.stamp, a.manifest)
        else:
            msg = md_uninstall(a.file, a.dry_run, a.stamp, a.manifest)
    except ConfigError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    except UnicodeDecodeError as e:
        print(f"error: {getattr(a, 'file', '')} is not UTF-8 text ({e.reason}); not touching it. "
              "Fix or move the file, then run ./install.sh again.", file=sys.stderr)
        return 2
    except OSError as e:
        print(f"error: could not read or write {e.filename or getattr(a, 'file', '')}: {e.strerror or e}. "
              "Check that the file and its folder belong to you and are writable, then run ./install.sh again.",
              file=sys.stderr)
        return 2
    print(msg)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
